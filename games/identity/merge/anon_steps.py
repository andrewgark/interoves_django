"""Перенос анонимного прогресса на залогиненного пользователя."""
import json

from django.db import transaction

from games.models import (
    AlphabettyDictSuggestion,
    AlphabettyPersonalDictWord,
    AnonAccountClaim,
    Attempt,
    BugReport,
    ChainTaskState,
    DailySolveTiming,
    HiddenAnonKey,
    HintAttempt,
    Like,
    PlayerAnalyticsState,
    PlayerCompletedGame,
    PlayerStartedGame,
    RaddleClueLike,
    RaddleUiState,
    ReplaySlot,
    SaladWordLike,
    StatisticsEvent,
)
from games.ops.analytics.persistence import (
    AnalyticsRowInvariantError,
    merge_analytics_state_rows,
    merge_completed_analytics_rows,
    merge_started_analytics_rows,
    reassign_or_merge_analytics_row,
)
from games.puzzles.alphabetty.core import normalize_word
from games.site.session.replay import replay_actor_key

ANON_MIGRATION_BATCH_SIZE = 200

ANON_MIGRATION_STEPS = (
    'prepare',
    'ui_states',
    'replays',
    'attempts',
    'hints',
    'states',
    'starts',
    'timings',
    'completions',
    'analytics',
    'personal_dict',
    'likes',
    'attributions',
    'reconcile',
    'finish',
)


@transaction.atomic
def claim_and_migrate_anon_history(user, anon_key):
    """Idempotently move guest-owned rows onto ``user``.

    Returns a dict with ``status`` (``ok``, ``hidden_anon``, ``claimed_elsewhere``)
    and move counts when status is ``ok``. Callers must already have proven
    browser possession of ``anon_key``.
    """
    if not user or not anon_key:
        return {'status': 'ok', 'moved_any': False}

    if HiddenAnonKey.objects.select_for_update().filter(anon_key=anon_key).exists():
        return {'status': 'hidden_anon', 'moved_any': False}
    claim = AnonAccountClaim.objects.select_for_update().filter(anon_key=anon_key).first()
    if claim is not None and claim.user_id != user.pk:
        return {'status': 'claimed_elsewhere', 'moved_any': False}
    before_counts = anon_migration_counts(anon_key)
    if claim is None and any(before_counts.values()):
        # get_or_create resolves the unique-key race if two authenticated
        # sessions try to claim the same browser identity simultaneously.
        claim, _ = AnonAccountClaim.objects.get_or_create(
            anon_key=anon_key,
            defaults={'user': user},
        )
        if claim.user_id != user.pk:
            return {'status': 'claimed_elsewhere', 'moved_any': False}

    from games.daily.completion.targeted_completion_reconciliation import completion_pairs_for_actor
    affected_pairs = completion_pairs_for_actor(anon_key=anon_key)

    moved_ui_states = migrate_anon_raddle_ui_states(user, anon_key)
    moved_replays = migrate_anon_replay_slots(user, anon_key)
    moved = Attempt.manager.filter(anon_key=anon_key, user__isnull=True, team__isnull=True).update(
        user=user,
        anon_key=None,
    )
    moved_hints = HintAttempt.objects.filter(anon_key=anon_key, user__isnull=True, team__isnull=True).update(
        user=user,
        anon_key=None,
    )
    moved_states = migrate_anon_chain_task_states(user, anon_key)
    moved_starts = migrate_anon_started_games(user, anon_key)
    moved_timings = migrate_anon_daily_timings(user, anon_key)
    moved_completions = migrate_anon_completed_games(user, anon_key)
    moved_analytics_state = migrate_anon_analytics_state(user, anon_key)
    moved_personal_dict = migrate_anon_personal_dict_words(user, anon_key)
    from games.puzzles.raddle.clue_likes import migrate_anon_clue_likes
    from games.puzzles.salad.word_likes import migrate_anon_word_likes
    moved_likes = (
        migrate_anon_likes(user, anon_key)
        + migrate_anon_clue_likes(user, anon_key)
        + migrate_anon_word_likes(user, anon_key)
    )
    moved_attributions = migrate_anon_attributions(user, anon_key)
    moved_bug_reports = moved_attributions['bug_reports']
    moved_dict_suggestions = moved_attributions['dict_suggestions']
    from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
    from games.daily.projection import schedule_full_projection_refresh
    from games.models import Game, TaskGroup
    for game_id, task_group_id in affected_pairs:
        game = Game.objects.filter(pk=game_id, project_id='sections').first()
        task_group = TaskGroup.objects.filter(pk=task_group_id).first()
        if game is not None and task_group is not None:
            schedule_full_projection_refresh(game, task_group)
        reconcile_task_group_actors(
            game_id=game_id,
            task_group_id=task_group_id,
            actor_keys={(None, user.pk, None), (None, None, anon_key)},
            include_group_actors=False,
        )
    moved_any = bool(
        moved or moved_hints or moved_states or moved_starts or moved_timings or moved_completions
        or moved_analytics_state or moved_personal_dict or moved_likes
        or moved_bug_reports or moved_dict_suggestions or moved_replays or moved_ui_states
    )
    if moved_any:
        StatisticsEvent.record(
            StatisticsEvent.KIND_ANON_ATTEMPTS_MIGRATED,
            user=user,
            anon_key=anon_key,
            moved=moved,
            moved_hints=moved_hints,
            moved_states=moved_states,
            moved_starts=moved_starts,
            moved_completions=moved_completions,
            moved_analytics_state=moved_analytics_state,
            moved_personal_dict=moved_personal_dict,
            moved_likes=moved_likes,
            moved_bug_reports=moved_bug_reports,
            moved_dict_suggestions=moved_dict_suggestions,
            moved_replays=moved_replays,
            moved_ui_states=moved_ui_states,
        )
    return {
        'status': 'ok',
        'moved_any': moved_any,
        'moved': moved,
        'moved_hints': moved_hints,
        'moved_states': moved_states,
        'moved_starts': moved_starts,
        'moved_completions': moved_completions,
        'moved_analytics_state': moved_analytics_state,
        'moved_personal_dict': moved_personal_dict,
        'moved_likes': moved_likes,
        'moved_bug_reports': moved_bug_reports,
        'moved_dict_suggestions': moved_dict_suggestions,
        'moved_replays': moved_replays,
        'moved_ui_states': moved_ui_states,
    }


def migrate_anon_history_step(
    user, anon_key, step, *, affected_pairs=(), pair_index=0,
    batch_size=ANON_MIGRATION_BATCH_SIZE,
):
    """Run one small, retryable part of anonymous-history migration.

    The browser drives these steps so no request holds the ASGI worker while a
    large guest history is being moved.  Every operation only touches rows
    still owned by ``anon_key`` and is therefore safe to retry after a timeout.
    """
    batch_size = max(1, int(batch_size))
    if step == 'prepare':
        with transaction.atomic():
            if HiddenAnonKey.objects.select_for_update().filter(anon_key=anon_key).exists():
                return {'status': 'hidden_anon', 'moved_any': False, 'complete': True}
            claim = AnonAccountClaim.objects.select_for_update().filter(anon_key=anon_key).first()
            if claim is not None and claim.user_id != user.pk:
                return {'status': 'claimed_elsewhere', 'moved_any': False, 'complete': True}
            counts = anon_migration_counts(anon_key)
            if claim is None and any(counts.values()):
                claim, _ = AnonAccountClaim.objects.get_or_create(
                    anon_key=anon_key, defaults={'user': user},
                )
                if claim.user_id != user.pk:
                    return {'status': 'claimed_elsewhere', 'moved_any': False, 'complete': True}
            return {
                'status': 'ok', 'moved_any': bool(any(counts.values())),
                'counts': counts, 'complete': True,
            }

    if step == 'attempts':
        with transaction.atomic():
            ids = list(Attempt.manager.filter(
                anon_key=anon_key, user__isnull=True, team__isnull=True,
            ).order_by('id').values_list('id', flat=True)[:batch_size])
            moved = Attempt.manager.filter(id__in=ids).update(user=user, anon_key=None)
        return {'status': 'ok', 'moved': moved, 'complete': not bool(ids) or moved < batch_size}
    if step == 'ui_states':
        moved = migrate_anon_raddle_ui_states(user, anon_key, batch_size=batch_size)
        if moved < batch_size:
            moved += migrate_anon_grid_puzzle_drafts(user, anon_key, batch_size=batch_size - moved)
        return {'status': 'ok', 'moved_ui_states': moved, 'complete': moved < batch_size}
    if step == 'replays':
        moved = migrate_anon_replay_slots(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_replays': moved, 'complete': moved < batch_size}
    if step == 'hints':
        with transaction.atomic():
            ids = list(HintAttempt.objects.filter(
                anon_key=anon_key, user__isnull=True, team__isnull=True,
            ).order_by('id').values_list('id', flat=True)[:batch_size])
            moved = HintAttempt.objects.filter(id__in=ids).update(user=user, anon_key=None)
        return {'status': 'ok', 'moved_hints': moved, 'complete': not bool(ids) or moved < batch_size}
    if step == 'states':
        moved = migrate_anon_chain_task_states(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_states': moved, 'complete': moved < batch_size}
    if step == 'starts':
        moved = migrate_anon_started_games(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_starts': moved, 'complete': moved < batch_size}
    if step == 'timings':
        moved = migrate_anon_daily_timings(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_timings': moved, 'complete': moved < batch_size}
    if step == 'completions':
        moved = migrate_anon_completed_games(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_completions': moved, 'complete': moved < batch_size}
    if step == 'analytics':
        moved = migrate_anon_analytics_state(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_analytics_state': moved, 'complete': moved < batch_size}
    if step == 'personal_dict':
        moved = migrate_anon_personal_dict_words(user, anon_key, batch_size=batch_size)
        return {'status': 'ok', 'moved_personal_dict': moved, 'complete': moved < batch_size}
    if step == 'likes':
        from games.puzzles.raddle.clue_likes import migrate_anon_clue_likes
        from games.puzzles.salad.word_likes import migrate_anon_word_likes
        moved = migrate_anon_likes(user, anon_key, batch_size=batch_size)
        moved_clues = migrate_anon_clue_likes(user, anon_key, batch_size=batch_size)
        moved_words = migrate_anon_word_likes(user, anon_key, batch_size=batch_size)
        return {
            'status': 'ok',
            'moved_likes': moved + moved_clues + moved_words,
            'complete': max(moved, moved_clues, moved_words) < batch_size,
        }
    if step == 'attributions':
        moved = migrate_anon_attributions(user, anon_key, batch_size=batch_size)
        return {
            'status': 'ok',
            'moved_bug_reports': moved['bug_reports'],
            'moved_dict_suggestions': moved['dict_suggestions'],
            'complete': moved['complete'],
        }
    if step == 'reconcile':
        pairs = list(affected_pairs)
        if pair_index >= len(pairs):
            return {'status': 'ok', 'reconciled': 0, 'pair_index': pair_index}
        game_id, task_group_id = pairs[pair_index]
        from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
        from games.daily.projection import schedule_full_projection_refresh
        from games.models import Game, TaskGroup
        game = Game.objects.filter(pk=game_id, project_id='sections').first()
        task_group = TaskGroup.objects.filter(pk=task_group_id).first()
        if game is not None and task_group is not None:
            schedule_full_projection_refresh(game, task_group)
        reconcile_task_group_actors(
            game_id=game_id,
            task_group_id=task_group_id,
            actor_keys={(None, user.pk, None), (None, None, anon_key)},
            include_group_actors=False,
        )
        return {'status': 'ok', 'reconciled': 1, 'pair_index': pair_index + 1}
    if step == 'finish':
        return {'status': 'ok'}
    raise ValueError('unknown anonymous migration step')


def migrate_anon_raddle_ui_states(user, anon_key, *, batch_size=None):
    """Move persistent Raddle UI drafts with the canonical anon actor."""
    moved = 0
    rows = list(RaddleUiState.objects.filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id')[:batch_size] if batch_size else RaddleUiState.objects.filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id'))
    for row in rows:
        target_replay_slot = None
        target_replay_run_id = row.replay_run_id
        if row.replay_slot_id:
            target_replay_slot = ReplaySlot.objects.filter(
                user=user,
                team__isnull=True,
                anon_key__isnull=True,
                game_id=row.game_id,
                task_group_id=row.task.task_group_id,
            ).first()
            if target_replay_slot is not None:
                target_replay_run_id = target_replay_slot.run_id
        existing = RaddleUiState.objects.filter(
            user=user,
            team__isnull=True,
            anon_key__isnull=True,
            task_id=row.task_id,
            game_id=row.game_id,
            game_mode=row.game_mode,
            replay_slot=target_replay_slot or row.replay_slot,
            replay_run_id=target_replay_run_id,
        ).first()
        if existing is None:
            row.user = user
            row.anon_key = None
            if target_replay_slot is not None:
                row.replay_slot = target_replay_slot
                row.replay_run_id = target_replay_run_id
                row.save(update_fields=['user', 'anon_key', 'replay_slot', 'replay_run_id', 'updated_at'])
            else:
                row.save(update_fields=['user', 'anon_key', 'updated_at'])
            moved += 1
            continue
        drafts = dict(row.drafts or {})
        drafts.update(existing.drafts or {})
        clue_marks = dict(row.clue_marks or {})
        clue_marks.update(existing.clue_marks or {})
        existing.drafts = drafts
        existing.clue_marks = clue_marks
        existing.revision = max(existing.revision, row.revision)
        existing.save(update_fields=['drafts', 'clue_marks', 'revision', 'updated_at'])
        row.delete()
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_grid_puzzle_drafts(user, anon_key, *, batch_size=None):
    """Move grid-puzzle drawings to the account; of two drawings the later one stays.

    Not part of ``anon_migration_counts``: a drawing alone is no reason to
    offer the transfer. The replay run id is kept: the replays step moves
    the guest's slot, run id and all, unless the account already has one.
    """
    from games.models import GridPuzzleDraft

    rows = GridPuzzleDraft.objects.filter(anon_key=anon_key, user__isnull=True).order_by('id')
    if batch_size:
        rows = rows[:batch_size]
    moved = 0
    for row in list(rows):
        actor_key, namespace_key = GridPuzzleDraft.identity_keys(
            user=user, replay_run_id=row.replay_run_id,
        )
        existing = GridPuzzleDraft.objects.select_for_update().filter(
            actor_key=actor_key, task_id=row.task_id, namespace_key=namespace_key,
        ).first()
        if existing is not None and existing.updated_at >= row.updated_at:
            row.delete()
        else:
            if existing is not None:
                existing.delete()
            # Keep updated_at: it decides between this and a newer browser copy.
            GridPuzzleDraft.objects.filter(pk=row.pk).update(
                user=user, anon_key=None, actor_key=actor_key,
            )
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_replay_slots(user, anon_key, *, batch_size=None):
    """Claim replay slots; an existing user slot wins deterministically."""
    if not user or not anon_key:
        return 0
    moved = 0
    rows = list(ReplaySlot.objects.select_for_update().filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('pk')[:batch_size] if batch_size else ReplaySlot.objects.select_for_update().filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('pk'))
    for row in rows:
        target = ReplaySlot.objects.select_for_update().filter(
            user=user, team__isnull=True, anon_key__isnull=True,
            game_id=row.game_id, task_group_id=row.task_group_id,
        ).first()
        if target is not None:
            row.delete()
        else:
            row.user = user
            row.anon_key = None
            row.actor_key = replay_actor_key(user=user)
            row.save(update_fields=['user', 'anon_key', 'actor_key', 'updated_at'])
        moved += 1
    return moved


def anon_migration_counts(anon_key):
    """Return all guest-owned data that has user-visible or analytic value."""
    if not anon_key:
        return {}
    return {
        'attempts': Attempt.manager.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'hints': HintAttempt.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'states': ChainTaskState.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'likes': Like.manager.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'raddle_clue_likes': RaddleClueLike.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'salad_word_likes': SaladWordLike.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'personal_dict': AlphabettyPersonalDictWord.objects.filter(
            anon_key=anon_key, user__isnull=True,
        ).count(),
        'started_games': PlayerStartedGame.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'daily_timings': DailySolveTiming.objects.filter(
            anon_key=anon_key, user__isnull=True,
        ).count(),
        'completed_games': PlayerCompletedGame.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'replay_slots': ReplaySlot.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'raddle_ui_states': RaddleUiState.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'analytics_states': PlayerAnalyticsState.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'bug_reports': BugReport.objects.filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).count(),
        'dict_suggestions': AlphabettyDictSuggestion.objects.filter(
            anon_key=anon_key, user__isnull=True,
        ).count(),
    }


def migrate_anon_attributions(user, anon_key, *, batch_size=None):
    """Attach guest reports/suggestions that do not need conflict merging."""
    if not user or not anon_key:
        return {'bug_reports': 0, 'dict_suggestions': 0}
    bug_ids = list(BugReport.objects.filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id').values_list('id', flat=True)[:batch_size] if batch_size else BugReport.objects.filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    ).order_by('id').values_list('id', flat=True))
    dict_ids = list(AlphabettyDictSuggestion.objects.filter(
        anon_key=anon_key, user__isnull=True,
    ).order_by('id').values_list('id', flat=True)[:batch_size] if batch_size else AlphabettyDictSuggestion.objects.filter(
        anon_key=anon_key, user__isnull=True,
    ).order_by('id').values_list('id', flat=True))
    moved_bug_reports = BugReport.objects.filter(id__in=bug_ids).update(user=user, anon_key=None)
    moved_dict_suggestions = AlphabettyDictSuggestion.objects.filter(id__in=dict_ids).update(user=user, anon_key=None)
    return {
        'bug_reports': moved_bug_reports,
        'dict_suggestions': moved_dict_suggestions,
        'complete': (not batch_size or (moved_bug_reports < batch_size and moved_dict_suggestions < batch_size)),
    }


def _parse_state(state_json):
    if not state_json:
        return None
    try:
        data = json.loads(state_json)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _solved_count(state_json):
    """Эвристика «насколько продвинут state» для merge anon→user.

    Поддерживает raddle (solved_indices), replacements (solved_lines),
    alphabetty (guesses/won) и wall (best_points).
    """
    data = _parse_state(state_json)
    if data is None:
        return -1
    solved = data.get('solved_indices')
    if isinstance(solved, list):
        return len(solved)
    solved_lines = data.get('solved_lines')
    if isinstance(solved_lines, list):
        return len(solved_lines)
    guesses = data.get('guesses')
    if isinstance(guesses, list):
        n = len(guesses)
        # Победа важнее любого незавершённого прогресса; среди побед — меньше попыток.
        if data.get('won'):
            return 10_000 - n
        return n
    best = data.get('best_points')
    if best is not None:
        try:
            return int(float(best))
        except (TypeError, ValueError):
            pass
    return -1


def _merge_alphabetty_states(anon_json, user_json):
    """Объединяет guesses Алфавитки; won=True если победил хоть один side."""
    anon = _parse_state(anon_json) or {}
    user = _parse_state(user_json) or {}
    anon_g = anon.get('guesses') if isinstance(anon.get('guesses'), list) else None
    user_g = user.get('guesses') if isinstance(user.get('guesses'), list) else None
    if anon_g is None or user_g is None:
        return None
    # Порядок: сначала более «продвинутый» state, затем недостающие из другого.
    if _solved_count(anon_json) >= _solved_count(user_json):
        primary, secondary = anon_g, user_g
    else:
        primary, secondary = user_g, anon_g
    seen = set()
    merged = []
    for g in list(primary) + list(secondary):
        if not isinstance(g, str) or g in seen:
            continue
        seen.add(g)
        merged.append(g)
    anon_hp = str(anon.get('hint_prefix') or '').strip().upper().replace('Ё', 'Е')
    user_hp = str(user.get('hint_prefix') or '').strip().upper().replace('Ё', 'Е')
    try:
        hints_taken = max(int(anon.get('hints_taken') or 0), int(user.get('hints_taken') or 0))
    except (TypeError, ValueError):
        hints_taken = max(len(anon_hp), len(user_hp))
    return json.dumps({
        'guesses': merged,
        'won': bool(anon.get('won') or user.get('won')),
        'hint_prefix': anon_hp if len(anon_hp) >= len(user_hp) else user_hp,
        'hints_taken': hints_taken,
    }, ensure_ascii=False)


def _rebuild_alphabetty_state_from_attempts(*, user, task, game, anon_json, user_json):
    """
    Восстановить состояние Алфавитки из реальных Attempt после переноса anon→user.

    JSON-merge двух независимых прохождений даёт невозможный порядок guesses
    (например, победное слово оказывается в середине, а ранние слова — после него).
    Для alphabetty порядок guesses семантически важен: он влияет на share и UI.
    """
    attempts = (
        Attempt.manager.filter(
            user=user,
            team__isnull=True,
            anon_key__isnull=True,
            task=task,
            game=game,
        )
        .exclude(time__isnull=True)
        .order_by('time', 'id')
    )
    guesses = []
    seen = set()
    won = False
    for attempt in attempts:
        word = normalize_word(attempt.text or '')
        if not word or word in seen:
            if attempt.status == 'Ok':
                won = True
            continue
        seen.add(word)
        guesses.append(word)
        if attempt.status == 'Ok':
            won = True

    if not guesses:
        return None

    anon = _parse_state(anon_json) or {}
    user_state = _parse_state(user_json) or {}
    anon_hp = str(anon.get('hint_prefix') or '').strip().upper().replace('Ё', 'Е')
    user_hp = str(user_state.get('hint_prefix') or '').strip().upper().replace('Ё', 'Е')
    try:
        hints_taken = max(int(anon.get('hints_taken') or 0), int(user_state.get('hints_taken') or 0))
    except (TypeError, ValueError):
        hints_taken = max(len(anon_hp), len(user_hp))

    return json.dumps({
        'guesses': guesses,
        'won': bool(won or anon.get('won') or user_state.get('won')),
        'hint_prefix': anon_hp if len(anon_hp) >= len(user_hp) else user_hp,
        'hints_taken': hints_taken,
    }, ensure_ascii=False)


def migrate_anon_personal_dict_words(user, anon_key, *, batch_size=None):
    """Переносит AlphabettyPersonalDictWord с anon_key на user. Возвращает число строк."""
    if not user or not anon_key:
        return 0
    moved = 0
    qs = AlphabettyPersonalDictWord.objects.filter(
        anon_key=anon_key, user__isnull=True,
    )
    rows = qs.order_by('id')[:batch_size] if batch_size else qs.iterator()
    for row in rows:
        if AlphabettyPersonalDictWord.objects.filter(user=user, word=row.word).exists():
            row.delete()
            moved += 1
            continue
        row.user = user
        row.anon_key = None
        row.save(update_fields=['user', 'anon_key'])
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_likes(user, anon_key, *, batch_size=None):
    """Переносит реакции anon→user, оставляя одну реакцию на задание.

    Если профиль уже успел поставить реакцию на то же задание, она считается
    более актуальной и анонимная реакция удаляется. Это одновременно убирает
    задвоение счётчика после повторного клика уже под авторизацией.

    Returns:
        int: сколько анонимных строк обработано (перенесено или схлопнуто).
    """
    if not user or not anon_key:
        return 0

    anon_rows = list(
        Like.manager.select_for_update()
        .filter(anon_key=anon_key, user__isnull=True, team__isnull=True)
        .order_by('task_id', '-id')[:batch_size] if batch_size else Like.manager.select_for_update()
        .filter(anon_key=anon_key, user__isnull=True, team__isnull=True)
        .order_by('task_id', '-id')
    )
    if not anon_rows:
        return 0

    task_ids = {row.task_id for row in anon_rows}
    user_qs = Like.manager.select_for_update().filter(
        user=user, team__isnull=True, anon_key__isnull=True,
    )
    non_null_task_ids = {task_id for task_id in task_ids if task_id is not None}
    user_rows = list(user_qs.filter(task_id__in=non_null_task_ids))
    if None in task_ids:
        user_rows.extend(user_qs.filter(task__isnull=True))

    anon_by_task = {}
    for row in anon_rows:
        anon_by_task.setdefault(row.task_id, []).append(row)
    user_by_task = {}
    for row in user_rows:
        user_by_task.setdefault(row.task_id, []).append(row)

    for task_id, rows in anon_by_task.items():
        existing = user_by_task.get(task_id) or []
        if existing:
            # Авторизованная реакция побеждает. Заодно нормализуем возможные
            # старые дубликаты профиля, оставляя самую новую строку.
            keep = max(existing, key=lambda row: row.id)
            duplicate_ids = [row.id for row in existing if row.id != keep.id]
            Like.manager.filter(id__in=duplicate_ids).delete()
            Like.manager.filter(id__in=[row.id for row in rows]).delete()
            continue

        # В норме анонимная строка одна. Если старые гонки оставили несколько,
        # последняя по id лучше всего отражает итоговый клик пользователя.
        keep = max(rows, key=lambda row: row.id)
        duplicate_ids = [row.id for row in rows if row.id != keep.id]
        Like.manager.filter(id__in=duplicate_ids).delete()
        keep.user = user
        keep.anon_key = None
        keep.save(update_fields=['user', 'anon_key'])

    return len(anon_rows)


def migrate_anon_chain_task_states(user, anon_key, *, batch_size=None):
    """
    Переносит ChainTaskState с anon_key на user.

    Attempt/HintAttempt уже могут быть перенесены отдельно; без этого шага
    UI (из Attempt.state) показывает прогресс, а чекер (из ChainTaskState)
    стартует с нуля — «крайние слова» отклоняют верные ответы на открытых ступеньках.

    Returns:
        int: сколько строк обработано (перенесено или смержено).
    """
    if not user or not anon_key:
        return 0
    moved = 0
    qs = ChainTaskState.objects.filter(
        anon_key=anon_key, user__isnull=True, team__isnull=True,
    )
    rows = qs.order_by('id')[:batch_size] if batch_size else qs.iterator()
    for row in rows:
        existing = ChainTaskState.objects.filter(
            user=user,
            team__isnull=True,
            anon_key__isnull=True,
            task_id=row.task_id,
            game_id=row.game_id,
            game_mode=row.game_mode,
            replay_slot=row.replay_slot,
        ).first()
        if existing is None:
            row.user = user
            row.anon_key = None
            row.save(update_fields=['user', 'anon_key', 'updated_at'])
            moved += 1
            continue
        merged = None
        if getattr(row.task, 'task_type', None) == 'alphabetty':
            merged = _rebuild_alphabetty_state_from_attempts(
                user=user,
                task=row.task,
                game=row.game,
                anon_json=row.state,
                user_json=existing.state,
            )
        if merged is None:
            merged = _merge_alphabetty_states(row.state, existing.state)
        if merged is not None:
            if _solved_count(row.state) > _solved_count(existing.state):
                existing.last_attempt = row.last_attempt
            existing.state = merged
            existing.save(update_fields=['state', 'last_attempt', 'updated_at'])
        elif _solved_count(row.state) > _solved_count(existing.state):
            existing.state = row.state
            existing.last_attempt = row.last_attempt
            existing.save(update_fields=['state', 'last_attempt', 'updated_at'])
        row.delete()
        if getattr(row.task, 'task_type', None) == 'word_salad':
            # Перенесённые гостевые попытки хранят state своего прохождения
            # с нуля; результат Салатика берётся по последней попытке, поэтому
            # без переигровки поздний гостевой ход обнуляет решённый салат.
            from games.ops.workers.jobs.recheck import recheck_word_salad_actor
            recheck_word_salad_actor(
                row.task,
                user=user,
                replay_slot=row.replay_slot,
                game=row.game,
                notify=False,
            )
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_started_games(user, anon_key, *, batch_size=None):
    """Merge unique server-side game starts from an anonymous actor into a user."""
    if not user or not anon_key:
        return 0
    moved = 0
    rows = list(
        PlayerStartedGame.objects.select_for_update().filter(
            anon_key=anon_key,
            user__isnull=True,
            team__isnull=True,
        ).order_by('game_instance_id', 'pk')[:batch_size] if batch_size else PlayerStartedGame.objects.select_for_update().filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).order_by('game_instance_id', 'pk')
    )
    for row in rows:
        reassign_or_merge_analytics_row(
            row,
            target_lookup={
                'user': user,
                'game_instance_id': row.game_instance_id,
            },
            identity_values={'user': user, 'anon_key': None},
            identity_update_fields=['user', 'anon_key'],
            merge_rows=merge_started_analytics_rows,
        )
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_daily_timings(user, anon_key, *, batch_size=None):
    """Move or merge daily active-time rows from an anonymous actor onto a user."""
    if not user or not anon_key:
        return 0
    from games.daily.timing import merge_timing_rows, migrate_timing_events

    migrate_timing_events(target_user=user, source_anon_key=anon_key, batch_size=batch_size)

    moved = 0
    rows = list(
        DailySolveTiming.objects.select_for_update().filter(
            anon_key=anon_key,
            user__isnull=True,
        )[:batch_size] if batch_size else DailySolveTiming.objects.select_for_update().filter(
            anon_key=anon_key, user__isnull=True,
        )
    )
    for row in rows:
        existing = DailySolveTiming.objects.select_for_update().filter(
            user=user,
            anon_key__isnull=True,
            game_id=row.game_id,
            task_group_id=row.task_group_id,
            replay_slot=row.replay_slot,
        ).first()
        if existing is None:
            row.user = user
            row.anon_key = None
            row.save(update_fields=['user', 'anon_key', 'updated_at'])
            moved += 1
            continue
        merge_timing_rows(existing, row)
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_completed_games(user, anon_key, *, batch_size=None):
    """Merge completion delivery state into the authenticated analytics actor."""
    if not user or not anon_key:
        return 0
    moved = 0
    rows = list(
        PlayerCompletedGame.objects.select_for_update().filter(
            anon_key=anon_key,
            user__isnull=True,
            team__isnull=True,
        ).order_by('game_instance_id', 'pk')[:batch_size] if batch_size else PlayerCompletedGame.objects.select_for_update().filter(
            anon_key=anon_key, user__isnull=True, team__isnull=True,
        ).order_by('game_instance_id', 'pk')
    )
    for row in rows:
        reassign_or_merge_analytics_row(
            row,
            target_lookup={
                'user': user,
                'game_instance_id': row.game_instance_id,
            },
            identity_values={'user': user, 'anon_key': None},
            identity_update_fields=['user', 'anon_key'],
            merge_rows=merge_completed_analytics_rows,
        )
        moved += 1
    return moved


@transaction.atomic
def migrate_anon_analytics_state(user, anon_key, *, batch_size=None):
    """Merge the anonymous activation marker into the authenticated actor."""
    if not user or not anon_key:
        return 0
    rows = list(PlayerAnalyticsState.objects.select_for_update().filter(
        anon_key=anon_key,
        user__isnull=True,
        team__isnull=True,
    ).order_by('pk')[:2])
    if not rows:
        return 0
    if len(rows) > 1:
        raise AnalyticsRowInvariantError(
            'PlayerAnalyticsState has multiple rows for anonymous claim source'
        )
    row = rows[0]
    reassign_or_merge_analytics_row(
        row,
        target_lookup={'user': user},
        identity_values={'user': user, 'anon_key': None},
        identity_update_fields=['user', 'anon_key', 'updated_at'],
        merge_rows=merge_analytics_state_rows,
    )
    return 1


def heal_orphaned_chain_states_from_migrate_events():
    """
    Для всех прошлых anon_attempts_migrated: догнать ChainTaskState,
    оставшиеся на anon_key. Возвращает (events, rows_moved).
    """
    from django.contrib.auth import get_user_model

    from games.models import StatisticsEvent

    User = get_user_model()
    events = 0
    rows = 0
    for ev in StatisticsEvent.objects.filter(
        kind=StatisticsEvent.KIND_ANON_ATTEMPTS_MIGRATED,
    ).iterator():
        payload = ev.payload or {}
        anon_key = payload.get('anon_key')
        if not anon_key or not ev.user_id:
            continue
        user = User.objects.filter(pk=ev.user_id).first()
        if user is None:
            continue
        n = migrate_anon_chain_task_states(user, anon_key)
        if n:
            events += 1
            rows += n
    return events, rows


def heal_orphaned_likes_from_migrate_events():
    """Догоняет реакции для уже состоявшихся anon→user восстановлений."""
    from django.contrib.auth import get_user_model

    from games.models import StatisticsEvent

    User = get_user_model()
    events = 0
    rows = 0
    for ev in StatisticsEvent.objects.filter(
        kind=StatisticsEvent.KIND_ANON_ATTEMPTS_MIGRATED,
    ).order_by('id').iterator():
        payload = ev.payload or {}
        anon_key = payload.get('anon_key')
        if not anon_key or not ev.user_id:
            continue
        user = User.objects.filter(pk=ev.user_id).first()
        if user is None:
            continue
        n = migrate_anon_likes(user, anon_key)
        if n:
            events += 1
            rows += n
    return events, rows
