import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from games.models import CHAIN_TASK_TYPES, Attempt, ChainTaskState, Game, GameTaskGroup, Team
from games.realtime.db import lock_or_create_state_row
from games.realtime.track_compat import track_actor_task_change, track_attempt_change
from games.site.views.game.attempt import check_attempt


def recheck(_, attempt_id, *, notify=True):
    attempt = get_object_or_404(Attempt, id=attempt_id)
    _resend_give_up_answer(attempt)
    try:
        check_attempt(attempt)
        attempt.skip = False
        attempt.save()
    except Exception as e:
        print('SKIP Attempt {} while RECHECKING'.format(attempt))
        print('REASON: {}'.format(e))
        attempt.skip = True
        attempt.save()
    if attempt.task.task_type not in CHAIN_TASK_TYPES:
        from games.ops.analytics.events import reconcile_completed_game_after_recheck
        reconcile_completed_game_after_recheck(
            task=attempt.task,
            game=attempt.game,
            team=attempt.team,
            user=attempt.user if attempt.user_id else None,
            anon_key=attempt.anon_key,
        )
    if notify:
        track_attempt_change(attempt, reason='attempt.rechecked')
    return attempt


def _resend_give_up_answer(attempt):
    """«Сдаться» отправила авторский ответ: после правки ответов в консоли — новый."""
    from games.gameplay.give_up import author_answer, is_give_up_attempt

    if attempt.task is None or attempt.task.task_type in CHAIN_TASK_TYPES:
        return
    if not is_give_up_attempt(attempt):
        return
    answer = author_answer(attempt.task)
    if answer and attempt.text != answer:
        attempt.text = answer


def _recheck_many(attempts, *, reason):
    changed = {}
    for source in list(attempts):
        attempt = recheck(None, source.id, notify=False)
        key = (
            attempt.task_id,
            attempt.game_id,
            attempt.team_id,
            attempt.user_id,
            attempt.anon_key,
        )
        changed[key] = attempt
    for attempt in changed.values():
        track_attempt_change(attempt, reason=reason)
    return list(changed.values())


def recheck_full(_, attempt_id=None, task=None):
    if task is None:
        task = get_object_or_404(Attempt, id=attempt_id).task
    attempts = list(Attempt.manager.get_all_task_attempts(task=task, exclude_skip=False))
    if task.task_type in CHAIN_TASK_TYPES:
        actors = {(a.team_id, a.user_id, a.anon_key, a.game_id) for a in attempts}
        for team_id, user_id, anon_key, game_id in actors:
            recheck_chain_task(
                task=task,
                team=Team.objects.filter(pk=team_id).first() if team_id else None,
                user=User.objects.filter(pk=user_id).first() if user_id else None,
                anon_key=anon_key,
                game=Game.objects.get(pk=game_id),
            )
        return attempts
    result = _recheck_many(attempts, reason='task.rechecked_full')
    _reconcile_rechecked_attempts(result)
    return result


def _reconcile_rechecked_attempts(attempts):
    from games.ops.analytics.events import reconcile_completed_game_after_recheck

    seen = set()
    for attempt in attempts:
        key = (attempt.task_id, attempt.game_id, attempt.team_id, attempt.user_id, attempt.anon_key)
        if key in seen or attempt.task.task_type in CHAIN_TASK_TYPES:
            continue
        seen.add(key)
        reconcile_completed_game_after_recheck(
            task=attempt.task,
            game=attempt.game,
            team=attempt.team,
            user=attempt.user if attempt.user_id else None,
            anon_key=attempt.anon_key,
        )


def recheck_queue_from_this(_, attempt_id):
    this_attempt = get_object_or_404(Attempt, id=attempt_id)
    result = _recheck_many(Attempt.manager.get_all_attempts_after_equal(
        team=this_attempt.team, task=this_attempt.task,
        time=this_attempt.time, exclude_skip=False,
        user=this_attempt.user if this_attempt.user_id else None,
        anon_key=this_attempt.anon_key,
        game=this_attempt.game,
    ), reason='task.rechecked_from_attempt')
    _reconcile_rechecked_attempts(result)
    return result


def recheck_queue_from_next(_, attempt_id):
    this_attempt = get_object_or_404(Attempt, id=attempt_id)
    result = _recheck_many(Attempt.manager.get_all_attempts_after(
        team=this_attempt.team, task=this_attempt.task,
        time=this_attempt.time, exclude_skip=False,
        user=this_attempt.user if this_attempt.user_id else None,
        anon_key=this_attempt.anon_key,
        game=this_attempt.game,
    ), reason='task.rechecked_after_attempt')
    _reconcile_rechecked_attempts(result)
    return result


def recheck_team_task_all_chronological(_, attempt_id):
    """
    Перепроверить все посылки того же актора (команда / личный / аноним), что и у выбранной,
    по тому же заданию, в хронологическом порядке.

    Chain tasks (wall, replacements, raddle, alphabetty, word salad) are queued.
    The worker replays that one actor. Other task types still run in this request.
    """
    this_attempt = get_object_or_404(Attempt, id=attempt_id)
    task = this_attempt.task
    team = this_attempt.team
    user = this_attempt.user if this_attempt.user_id else None
    anon_key = this_attempt.anon_key

    if task.task_type in CHAIN_TASK_TYPES:
        from games.ops.workers.jobs.salad import enqueue_actor_rechecks
        if this_attempt.game_id is None:
            raise ValueError('chronological chain recheck needs the attempt game')
        return enqueue_actor_rechecks(
            task=task,
            game=this_attempt.game,
            actors=[(
                team.pk if team is not None else None,
                user.pk if user is not None else None,
                anon_key or None,
                this_attempt.replay_slot_id,
            )],
            coalesce=False,
        )

    attempts = Attempt.manager.get_all_attempts(
        team, task, exclude_skip=False, user=user, anon_key=anon_key,
        game=this_attempt.game, replay_slot=this_attempt.replay_slot_id,
    )
    result = _recheck_many(attempts, reason='task.rechecked_chronological')
    _reconcile_rechecked_attempts(result)
    return result


def _chain_state_actor_key(*, team=None, user=None, anon_key=None):
    if team is not None:
        return 'team:{}'.format(team.pk)
    if user is not None:
        return 'user:{}'.format(user.pk)
    return 'anon:{}'.format(anon_key)


def _chain_state_lookup(
    *, team, user, anon_key, task, game, game_mode, replay_slot, actor_key,
):
    # Callers that enumerate attempts pass replay_slot_id, while interactive
    # repair paths may pass a ReplaySlot instance. Django accepts either form
    # for the ForeignKey lookup, but the diagnostic key must always be scalar.
    replay_slot_id = getattr(replay_slot, 'pk', replay_slot)
    replay_slot_key = replay_slot_id or 0
    return {
        'team': team,
        'user': user,
        'anon_key': anon_key,
        'task': task,
        'game': game,
        'game_mode': game_mode,
        'replay_slot_id': replay_slot_id,
        'replay_slot_key': replay_slot_key,
        'actor_key': actor_key,
    }


def _actor_has_no_chain_history(task, *, game, team, user, anon_key, replay_slot):
    """True when a recheck would only create empty ChainTaskState rows.

    Batch rechecks list their actors up front.  By the time an item runs, a
    guest may have been merged into a profile; recreating an empty row for the
    old anon_key then blocks that merge's final "no guest rows left" check.
    """
    if ChainTaskState.objects.filter(
        team=team, user=user, anon_key=anon_key,
        task=task, game=game, replay_slot=replay_slot,
    ).exists():
        return False
    attempts = Attempt.manager._filter_by_actor(
        Attempt.manager.filter(task=task, game=game),
        team=team, user=user, anon_key=anon_key,
    )
    return not attempts.filter(replay_slot=replay_slot).exists()


def recheck_chain_task(
    task, team=None, user=None, anon_key=None, game=None, *, replay_slot=None,
    notify=True, pending_resolution=None,
):
    """
    Optimised full recheck for wall / replacements_lines.

    Replays ALL attempts for one actor+task pair in a single transaction:
    - One DB read for all attempts.
    - State carried in memory between attempts; no per-attempt DB round-trip.
    - Both game_mode buckets (general / tournament) are rebuilt in one pass.
    - ChainTaskState rows are locked at the start so concurrent submissions
      are blocked until recheck completes.
    - Each Attempt.state is updated in the DB as the audit trail.
    """
    from games.ops.analytics.events import reconcile_completed_game_after_recheck
    from games.puzzles.core.check_runtime import CheckerFactory

    if game is None:
        game = GameTaskGroup.resolve_game_for_task(task)
    if game is None:
        raise ValueError('recheck_chain_task: pass game= for tasks in multiple games')
    if _actor_has_no_chain_history(
        task, game=game, team=team, user=user, anon_key=anon_key, replay_slot=replay_slot,
    ):
        return

    with transaction.atomic():
        # The actor-context key arbitrates first-row creation.  Do not lock the
        # Task row here: that would serialize unrelated actors on the same task.
        actor_key = _chain_state_actor_key(team=team, user=user, anon_key=anon_key)
        for mode in ('general', 'tournament'):
            lookup = _chain_state_lookup(
                team=team, user=user, anon_key=anon_key,
                task=task, game=game, game_mode=mode,
                replay_slot=replay_slot, actor_key=actor_key,
            )
            lock_or_create_state_row(
                queryset=ChainTaskState.objects.filter(**lookup),
                task=task,
                lookup=lookup,
                defaults={'state': None},
            )
        locked_rows = {
            row.game_mode: row
            for row in ChainTaskState.objects.select_for_update().filter(
                team=team, user=user, anon_key=anon_key, task=task, game=game,
                replay_slot=replay_slot,
            )
        }
        # Reset both chains.
        for row in locked_rows.values():
            row.state = None
            row.last_attempt = None

        checker_type = task.get_checker()
        checker_data = task.checker_data or ''
        from games.models import CheckerType as CT
        if task.task_type == 'replacements_lines':
            checker_type = CT.objects.get(id='replacements_lines')
        elif task.task_type == 'raddle':
            checker_type = CT.objects.get(id='raddle')
        checker_factory = CheckerFactory()
        accepted_attempt_ids = set((pending_resolution or {}).get('attempt_ids', ()))
        accepted_scopes = (pending_resolution or {}).get('scopes', ())

        # current in-memory chain state per game_mode
        states = {'general': None, 'tournament': None}

        attempts = Attempt.manager.get_all_attempts(
            team, task, exclude_skip=False, user=user, anon_key=anon_key,
            game=game, replay_slot=replay_slot,
        )
        replayed_attempts = []

        for attempt in attempts:
            mode = game.get_current_mode(attempt)
            last_state = states[mode]
            accepted_pending = attempt.status == 'Pending' and _pending_is_accepted(
                attempt,
                pending_resolution or {},
                accepted_attempt_ids=accepted_attempt_ids,
                accepted_scopes=accepted_scopes,
            )
            if attempt.status == 'Pending' and not accepted_pending:
                continue
            try:
                checker = checker_factory.create_checker(checker_type, checker_data, last_state)
                result = checker.check(attempt.text, attempt)
                _apply_replay_status(attempt, result, mode)
                attempt.points = Decimal(str(result.points or 0))
                if task.task_type != 'word_salad':
                    attempt.points *= task.get_points()
                attempt.state = result.state
                if task.task_type == 'word_salad':
                    attempt.comment = result.comment
                attempt.skip = False
                if accepted_pending and attempt.status == 'Pending' and attempt.possible_status:
                    attempt.status = attempt.possible_status
            except Exception as e:
                print('SKIP Attempt {} while RECHECKING chain'.format(attempt))
                print('REASON: {}'.format(e))
                attempt.skip = True
                attempt.state = last_state  # preserve previous state so chain continues
            replayed_attempts.append(attempt)

            if not attempt.skip:
                states[mode] = attempt.state
                if mode in locked_rows:
                    locked_rows[mode].state = attempt.state
                    locked_rows[mode].last_attempt = attempt

        if replayed_attempts:
            # Attempt.save() also schedules one projection/difficulty update per
            # row.  Chain replay already reconciles the actor/task projection
            # once below, so persist the replay result in one write and mark
            # difficulty dirty once explicitly.
            Attempt.manager.bulk_update(
                replayed_attempts,
                ['status', 'possible_status', 'points', 'state', 'comment', 'skip'],
            )
            from games.daily.difficulty.core import mark_game_difficulty_changed
            transaction.on_commit(
                lambda task_id=task.pk, game_id=game.pk, task_group_id=task.task_group_id:
                mark_game_difficulty_changed(
                    task_id=task_id,
                    game_id=game_id,
                    task_group_id=task_group_id,
                )
            )

        # Persist updated ChainTaskState rows.
        for row in locked_rows.values():
            row.save(update_fields=['state', 'last_attempt', 'updated_at'])

        if replay_slot is None:
            reconcile_completed_game_after_recheck(
                task=task,
                game=game,
                team=team,
                user=user,
                anon_key=anon_key,
            )
            if getattr(game, 'project_id', None) == 'sections':
                from games.daily.projection import mark_projection_dirty
                transaction.on_commit(
                    lambda game=game, task_group=task.task_group:
                    mark_projection_dirty(game, task_group, full=True),
                )

    if notify:
        track_actor_task_change(
            task,
            team=team,
            user=user,
            anon_key=anon_key,
            game=game,
            reason='task.chain_rechecked',
        )


def _word_salad_actor_keys(task, game):
    keys = set()
    for qs in (
        Attempt.manager.filter(task=task, game=game).values_list(
            'team_id', 'user_id', 'anon_key', 'replay_slot_id',
        ),
        ChainTaskState.objects.filter(task=task, game=game).values_list(
            'team_id', 'user_id', 'anon_key', 'replay_slot_id',
        ),
    ):
        for team_id, user_id, anon_key, replay_slot_id in qs:
            keys.add((team_id, user_id, anon_key or None, replay_slot_id))
    return keys


def _resolve_word_salad_actor(team_id, user_id, anon_key, replay_slot_id=None):
    team = Team.objects.filter(pk=team_id).first() if team_id else None
    if team_id and team is None:
        return None
    user = User.objects.filter(pk=user_id).first() if user_id else None
    if user_id and user is None:
        return None
    return {
        'team': team,
        'user': user,
        'anon_key': anon_key,
        'replay_slot': replay_slot_id,
    }


def _word_salad_attempts(task, *, team=None, user=None, anon_key=None, game=None, replay_slot=None):
    queryset = Attempt.manager._filter_by_actor(
        Attempt.manager.filter(task=task),
        team=team,
        user=user,
        anon_key=anon_key,
    )
    if game is not None:
        queryset = queryset.filter(game=game)
    queryset = queryset.filter(replay_slot=replay_slot)
    return list(queryset.order_by('time', 'id'))


def _expand_salad_active_for_path(last_state, text, cells=16):
    from games.puzzles.salad.rules import dump_state, load_state

    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    action = (payload.get('action') or 'solve').strip().lower()
    if action == 'hint':
        return None
    try:
        path = [int(value) for value in payload.get('path', [])]
    except (TypeError, ValueError):
        return None
    needed = [index for index in path if 0 <= index < cells]
    if not needed:
        return None
    state = load_state(last_state, cells)
    active = set(state.get('active') or [])
    if all(index in active for index in needed):
        return None
    state['active'] = sorted(active | set(needed))
    return dump_state(state)


def _check_word_salad_attempt(checker_type, checker_data, last_state, attempt, *, expand_active=False):
    from games.puzzles.core.check_runtime import CheckerFactory
    from games.puzzles.salad.rules import (
        EXTRA_FOUND_COMMENT,
        SIDE_FOUND_COMMENTS,
        dump_state,
        load_state,
        score_for_state,
    )

    checker = CheckerFactory().create_checker(checker_type, checker_data, last_state)
    result = checker.check(attempt.text, attempt)
    if not expand_active or result.status != 'Wrong':
        return result
    expanded = _expand_salad_active_for_path(
        last_state, attempt.text, cells=len(getattr(checker, 'grid', None) or ()) or 16,
    )
    if expanded is None:
        return result
    retry = CheckerFactory().create_checker(checker_type, checker_data, expanded).check(
        attempt.text, attempt,
    )
    if retry.status not in ('Ok', 'Partial'):
        return result
    if (retry.comment or '') in (*SIDE_FOUND_COMMENTS, EXTRA_FOUND_COMMENT):
        cells = len(getattr(checker, 'grid', None) or ()) or 16
        merged = load_state(retry.state, cells)
        original = load_state(last_state, cells)
        merged['active'] = original.get('active', merged.get('active'))
        retry.state = dump_state(merged)
        retry.points = score_for_state(merged)
    return retry


def _apply_replay_status(attempt, result, mode):
    """Apply checker status using the same tournament split as check_attempt."""
    was_resolved = attempt.status != 'Pending'
    attempt.possible_status = None
    if mode == 'tournament' and result.status != 'Ok':
        attempt.possible_status = result.status
        # A manual "NO" resolves a pending attempt to its hidden checker
        # status.  Replaying a later accepted answer must not turn that
        # already-resolved attempt back into Pending.
        attempt.status = result.status if was_resolved else result.tournament_status
    else:
        attempt.status = result.status


def _pending_is_accepted(
    attempt, pending_resolution, *, accepted_attempt_ids=None, accepted_scopes=None,
):
    if not pending_resolution or pending_resolution.get('version', 1) != 1:
        return False
    if accepted_attempt_ids is None:
        accepted_attempt_ids = set(pending_resolution.get('attempt_ids', ()))
    if attempt.pk in accepted_attempt_ids:
        return True
    try:
        payload = json.loads(attempt.text)
    except (TypeError, ValueError):
        return False
    scopes = pending_resolution.get('scopes', ()) if accepted_scopes is None else accepted_scopes
    if attempt.task.task_type == 'wall':
        words = sorted(str(x).strip().lower() for x in payload.get('words', []))
        return {'type': 'wall_words', 'value': words} in scopes
    if attempt.task.task_type == 'replacements_lines':
        try:
            line = int(payload['line_index'])
        except (KeyError, TypeError, ValueError):
            return False
        return {'type': 'replacement_line', 'value': line} in scopes
    return False


def _checker_extension_actor_is_complete(
    task, game, *, team=None, user=None, anon_key=None, replay_slot=None,
    pending_resolution=None,
):
    """Return whether a non-selected actor can skip a monotonic checker replay.

    This is intentionally narrow: only the admin "ДА" path marks a replay as
    ``checker_extension``.  A direct task edit, points change, or full replay
    keeps the conservative all-actors behavior.
    """
    pending_resolution = pending_resolution or {}
    if pending_resolution.get('replay_mode') != 'checker_extension':
        return False
    selected = {
        tuple(key) for key in pending_resolution.get('actor_keys', ())
    }
    current = (team.pk if team is not None else None,
               user.pk if user is not None else None,
               anon_key or None, replay_slot)
    if current in selected:
        return False

    modes = ('general', 'tournament') if game.is_tournament else ('general',)
    states = list(ChainTaskState.objects.filter(
        task=task, game=game, team=team, user=user, anon_key=anon_key,
        replay_slot=replay_slot, game_mode__in=modes,
    ).values_list('state', flat=True))
    if len(states) != len(modes) or any(not state for state in states):
        return False

    try:
        parsed_states = [json.loads(state) for state in states]
    except (TypeError, ValueError):
        return False

    if task.task_type == 'replacements_lines':
        from games.puzzles.replacements.lines import parse_replacements_lines_text
        parsed = parse_replacements_lines_text(
            task.text or '', (task.checker_data or '').strip() or None,
        )
        total_lines = len(parsed.get('answers') or [])
        return total_lines > 0 and all(
            len(state.get('solved_lines') or []) >= total_lines
            for state in parsed_states
        )

    if task.task_type == 'wall':
        try:
            checker_data = json.loads(task.checker_data or '{}')
            max_points = (
                checker_data['points_words'] + checker_data['points_explanation']
            ) * len(checker_data['answers'])
        except (KeyError, TypeError, ValueError):
            return False
        return all(
            (state.get('best_points') or 0) >= max_points
            for state in parsed_states
        )

    return False


def _apply_word_salad_check_result(attempt, result, mode):
    _apply_replay_status(attempt, result, mode)
    from games.puzzles.salad.puzzle import scale_points
    attempt.points = scale_points(attempt.task, result.points)
    attempt.state = result.state
    attempt.comment = result.comment
    attempt.skip = False


def _replay_word_salad_attempts(
    task,
    game,
    locked_rows,
    attempts,
    *,
    expand_active=False,
    persist=True,
    pending_resolution=None,
):
    checker_type = task.get_checker()
    checker_data = task.checker_data or ''
    for row in locked_rows.values():
        row.state = None
        row.last_attempt = None
    states = {'general': None, 'tournament': None}
    last_by_mode = {}
    pending_resolution = pending_resolution or {}
    accepted_attempt_ids = set(pending_resolution.get('attempt_ids', ()))
    accepted_scopes = pending_resolution.get('scopes', ())

    for attempt in attempts:
        accepted_pending = attempt.status == 'Pending' and _pending_is_accepted(
            attempt,
            pending_resolution,
            accepted_attempt_ids=accepted_attempt_ids,
            accepted_scopes=accepted_scopes,
        )
        if attempt.status == 'Pending' and not accepted_pending:
            continue
        mode = game.get_current_mode(attempt)
        last_state = states[mode]
        try:
            result = _check_word_salad_attempt(
                checker_type,
                checker_data,
                last_state,
                attempt,
                expand_active=expand_active,
            )
            _apply_word_salad_check_result(attempt, result, mode)
            if accepted_pending and attempt.status == 'Pending' and attempt.possible_status:
                attempt.status = attempt.possible_status
        except Exception as exc:
            print('SKIP Attempt {} while RECHECKING word salad'.format(attempt))
            print('REASON: {}'.format(exc))
            attempt.skip = True
            attempt.state = last_state
        if persist:
            attempt.save()
        if not attempt.skip:
            states[mode] = attempt.state
            last_by_mode[mode] = attempt
            if persist and mode in locked_rows:
                locked_rows[mode].state = attempt.state
                locked_rows[mode].last_attempt = attempt
    return states, last_by_mode


def _credit_new_word_salad_answers(
    task,
    *,
    team=None,
    user=None,
    anon_key=None,
    replay_slot=None,
    game=None,
    last_ok_times=None,
    attempts=None,
    pending_resolution=None,
):
    from games.puzzles.salad.rules import find_paths, load_state, parse_task_payload

    last_ok_times = last_ok_times or {}
    grid, words, _rare_words = parse_task_payload(task.checker_data, task.answer or '')
    created = []

    for mode, last_ok_time in last_ok_times.items():
        if last_ok_time is None:
            continue
        preview = [
            attempt for attempt in attempts
            if not attempt.skip and game.get_current_mode(attempt) == mode and attempt.time <= last_ok_time
        ]
        seen_texts = {attempt.text for attempt in preview}
        states, _last = _replay_word_salad_attempts(
            task,
            game,
            {},
            preview,
            expand_active=True,
            persist=False,
            pending_resolution=pending_resolution,
        )
        state = load_state(states.get(mode), len(grid))
        solved = set(state.get('solved_indices') or [])
        if len(solved) >= len(words):
            continue
        active_now = state.get('active') or []
        for index, word in enumerate(words):
            if index in solved:
                continue
            paths = find_paths(grid, word, active=active_now, limit=1)
            if not paths:
                paths = find_paths(grid, word, active=range(len(grid)), limit=1)
            if not paths:
                continue
            text = json.dumps({'action': 'solve', 'path': paths[0]}, ensure_ascii=False)
            if text in seen_texts:
                continue
            attempt = Attempt(
                team=team,
                user=user,
                anon_key=anon_key,
                task=task,
                game=game,
                replay_slot_id=replay_slot,
                text=text,
                status='Pending',
                points=0,
            )
            attempt.save()
            Attempt.manager.filter(pk=attempt.pk).update(time=last_ok_time)
            attempt.time = last_ok_time
            created.append(attempt)
            seen_texts.add(text)
            solved.add(index)
    return created


def recheck_word_salad_actor(
    task,
    *,
    team=None,
    user=None,
    anon_key=None,
    replay_slot=None,
    game=None,
    notify=True,
    pending_resolution=None,
):
    """Rebuild one actor's Word Salad chain and credit new required words at last Ok time."""
    if game is None:
        game = GameTaskGroup.resolve_game_for_task(task)
    if game is None:
        raise ValueError('recheck_word_salad_actor: pass game= for tasks in multiple games')
    if _actor_has_no_chain_history(
        task, game=game, team=team, user=user, anon_key=anon_key, replay_slot=replay_slot,
    ):
        return {'credited': 0, 'attempts': 0, 'changed': False}

    credited = 0
    replay_pending_resolution = dict(pending_resolution or {})
    from games.daily.projection.outbox import suppress_actor_projection_refresh
    # Sections releases get a full projection refresh on commit below, so
    # the per-attempt actor wake-ups from the replay are redundant.
    with transaction.atomic(), suppress_actor_projection_refresh():
        # Daily section games are permanently non-tournament.  Creating an
        # empty tournament projection for every actor here made the repair
        # path recreate the very rows it was supposed to remove.
        modes = ('general', 'tournament') if game.is_tournament else ('general',)
        actor_key = _chain_state_actor_key(team=team, user=user, anon_key=anon_key)
        for mode in modes:
            lookup = _chain_state_lookup(
                team=team, user=user, anon_key=anon_key,
                task=task, game=game, game_mode=mode,
                replay_slot=replay_slot, actor_key=actor_key,
            )
            lock_or_create_state_row(
                queryset=ChainTaskState.objects.filter(**lookup),
                task=task,
                lookup=lookup,
                defaults={'state': None},
            )
        locked_rows = {
            row.game_mode: row
            for row in ChainTaskState.objects.select_for_update().filter(
                team=team, user=user, anon_key=anon_key,
                task=task, game=game, replay_slot_id=replay_slot,
            )
        }
        states_before = {mode: row.state for mode, row in locked_rows.items()}
        attempts = _word_salad_attempts(
            task,
            team=team, user=user, anon_key=anon_key, game=game,
            replay_slot=replay_slot,
        )
        last_ok_times = {}
        for attempt in attempts:
            if attempt.skip or attempt.status != 'Ok':
                continue
            last_ok_times[game.get_current_mode(attempt)] = attempt.time

        if last_ok_times:
            created = _credit_new_word_salad_answers(
                task,
                team=team,
                user=user,
                anon_key=anon_key,
                replay_slot=replay_slot,
                game=game,
                last_ok_times=last_ok_times,
                attempts=attempts,
                pending_resolution=pending_resolution,
            )
            credited = len(created)
            if created:
                replay_pending_resolution.setdefault('version', 1)
                replay_pending_resolution['attempt_ids'] = tuple(
                    replay_pending_resolution.get('attempt_ids', ())
                ) + tuple(attempt.pk for attempt in created)
                attempts = _word_salad_attempts(
                    task,
                    team=team, user=user, anon_key=anon_key, game=game,
                    replay_slot=replay_slot,
                )

        _replay_word_salad_attempts(
            task,
            game,
            locked_rows,
            attempts,
            expand_active=True,
            persist=True,
            pending_resolution=replay_pending_resolution,
        )
        for mode, row in locked_rows.items():
            row.state = _keep_opened_letters(states_before.get(mode), row.state)
            row.save(update_fields=['state', 'last_attempt', 'updated_at'])
        # An edit of the side lists alone (rare words, say) mostly leaves the
        # board as it was; then the player's open card is still right and a
        # pushed copy would only cut off the word being traced.
        changed = bool(credited) or any(
            _word_salad_state_differs(states_before.get(mode), row.state)
            for mode, row in locked_rows.items()
        )
        # Rechecks can change the authoritative completion state in either
        # direction.  Keep the canonical PCG in the same transaction and use
        # the repair path so historical corrections never emit goals.
        if replay_slot is None:
            from games.ops.analytics.events import reconcile_completed_game_after_recheck
            reconcile_completed_game_after_recheck(
                task=task,
                game=game,
                team=team,
                user=user,
                anon_key=anon_key,
            )
            if getattr(game, 'project_id', None) == 'sections':
                from games.daily.projection import mark_projection_dirty
                transaction.on_commit(
                    lambda game=game, task_group=task.task_group:
                    mark_projection_dirty(game, task_group, full=True),
                )

    if notify and changed:
        track_actor_task_change(
            task,
            team=team,
            user=user,
            anon_key=anon_key,
            game=game,
            reason='task.word_salad_rechecked',
        )
    return {'credited': credited, 'attempts': len(attempts), 'changed': changed}


def _keep_opened_letters(before, after):
    """A replay must not close a letter the player has paid for.

    A hint opens the first letter not known from the alphabet. When an edit
    takes a neighbouring answer away, the replayed hint opens an earlier letter.
    """
    from games.puzzles.salad.rules import dump_state, load_state
    if not before or not after:
        return after
    opened = load_state(before)['hint_reveals']
    state = load_state(after)
    kept = {index: max(count, opened.get(index, 0)) for index, count in state['hint_reveals'].items()}
    if kept == state['hint_reveals']:
        return after
    state['hint_reveals'] = kept
    return dump_state(state)


def _word_salad_state_differs(before, after):
    from games.puzzles.salad.rules import load_state
    return load_state(before) != load_state(after)


def recheck_word_salad_task(task, *, game=None, notify=True):
    """Recheck every actor on a Word Salad task, keeping completed times stable."""
    if task.task_type != 'word_salad':
        raise ValueError('recheck_word_salad_task only supports word_salad tasks')
    if game is None:
        game = GameTaskGroup.resolve_game_for_task(task)
    if game is None:
        raise ValueError('recheck_word_salad_task: pass game= for tasks in multiple games')

    stats = {'actors': 0, 'credited': 0, 'attempts': 0}
    for team_id, user_id, anon_key, replay_slot_id in sorted(
        _word_salad_actor_keys(task, game),
        key=lambda item: (item[0] or '', item[1] or 0, item[2] or '', item[3] or 0),
    ):
        actor = _resolve_word_salad_actor(
            team_id, user_id, anon_key, replay_slot_id,
        )
        if actor is None:
            continue
        result = recheck_word_salad_actor(task, game=game, notify=notify, **actor)
        stats['actors'] += 1
        stats['credited'] += result['credited']
        stats['attempts'] += result['attempts']
    return stats


def sync_word_salad_finds(
    task,
    raw_words,
    *,
    team=None,
    user=None,
    anon_key=None,
    game=None,
    replay_slot=None,
):
    """Persist localStorage finds against the current answer/rare/near/extra lists."""
    from games.puzzles.salad.rules import (
        _FOUND_EXTRA_LIMIT,
        EXTRA_FOUND_COMMENT,
        LEGACY_RARE_FOUND_COMMENT,
        NEAR_FOUND_COMMENT,
        RARE_FOUND_COMMENT,
        classify_side_finds,
        find_paths,
        load_state,
        normalize_word,
        parse_task_puzzle,
    )

    if game is None:
        game = GameTaskGroup.resolve_game_for_task(task)
    if game is None:
        raise ValueError('sync_word_salad_finds: pass game= for tasks in multiple games')

    words_in = []
    seen = set()
    for raw in raw_words or []:
        word = normalize_word(raw)
        if not word or word in seen:
            continue
        seen.add(word)
        words_in.append(word)
        if len(words_in) >= _FOUND_EXTRA_LIMIT:
            break

    credited = {'extra': [], 'rare': [], 'near': [], 'answer': []}
    if task.task_type != 'word_salad' or not words_in:
        return {'credited': credited, 'state': None}

    with transaction.atomic():
        probe = Attempt(
            time=timezone.now(), task=task, game=game,
            team=team, user=user, anon_key=anon_key,
            replay_slot=replay_slot,
        )
        mode = game.get_current_mode(probe)
        # Not get_or_create: on MySQL the loser of a first-row race (a page
        # load syncing finds while the first word goes in) re-reads its stale
        # snapshot after the IntegrityError and fails with DoesNotExist.
        lookup = {
            'team': team, 'user': user, 'anon_key': anon_key,
            'task': task, 'game': game, 'game_mode': mode, 'replay_slot': replay_slot,
        }
        row = lock_or_create_state_row(
            queryset=ChainTaskState.objects.filter(**lookup),
            task=task,
            lookup=lookup,
            defaults={'state': None},
        )
        grid, required, rares, nears = parse_task_puzzle(task.checker_data, task.answer or '')
        last_state = row.state
        state = load_state(last_state, len(grid))
        existing = _word_salad_attempts(
            task, team=team, user=user, anon_key=anon_key, game=game,
            replay_slot=replay_slot,
        )
        seen_texts = {attempt.text for attempt in existing}
        stamp = next(
            (
                attempt.time
                for attempt in reversed(existing)
                if not attempt.skip and attempt.time is not None
            ),
            None,
        )
        checker_type = task.get_checker()
        checker_data = task.checker_data or ''

        def known_words():
            rare_ui, near_ui, extra_ui = classify_side_finds(state, required, rares, nears)
            names = {item['normalized'] for item in rare_ui + near_ui}
            names.update(extra_ui)
            solved = set(state.get('solved_indices') or [])
            for index, required_word in enumerate(required):
                if index in solved:
                    names.add(normalize_word(required_word))
            return names

        for word in words_in:
            if word in known_words():
                continue
            persisted = False
            for path in find_paths(grid, word, active=range(len(grid)), limit=8):
                text = json.dumps({'action': 'solve', 'path': path}, ensure_ascii=False)
                if text in seen_texts:
                    continue
                attempt = Attempt(
                    team=team, user=user, anon_key=anon_key,
                    task=task, game=game, text=text,
                    status='Pending', points=0,
                    replay_slot=replay_slot,
                )
                attempt.task_revision = task.attempt_revision
                result = _check_word_salad_attempt(
                    checker_type, checker_data, last_state, attempt,
                    expand_active=True,
                )
                if result.status not in ('Ok', 'Partial'):
                    continue
                _apply_word_salad_check_result(attempt, result, mode)
                attempt.save()
                if stamp is not None:
                    Attempt.manager.filter(pk=attempt.pk).update(time=stamp)
                    attempt.time = stamp
                seen_texts.add(text)
                last_state = attempt.state
                state = load_state(last_state, len(grid))
                row.state = last_state
                row.last_attempt = attempt
                comment = attempt.comment or ''
                if comment in (RARE_FOUND_COMMENT, LEGACY_RARE_FOUND_COMMENT):
                    credited['rare'].append(word)
                elif comment == NEAR_FOUND_COMMENT:
                    credited['near'].append(word)
                elif comment == EXTRA_FOUND_COMMENT:
                    credited['extra'].append(word)
                else:
                    credited['answer'].append(word)
                persisted = True
                break
            if not persisted:
                continue
        row.save(update_fields=['state', 'last_attempt', 'updated_at'])
    return {'credited': credited, 'state': last_state}
