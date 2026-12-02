"""Reset progress accidentally created before the current daily release."""

from __future__ import annotations

import logging
import time
from collections import defaultdict

from django.contrib.auth.models import User
from django.db import OperationalError, transaction
from django.db.models import F
from django.utils import timezone

from games.daily.page.section import current_number_for, publish_at_for, schedule_for
from games.daily.registry import DAILY_GAME_REGISTRY, get_daily_game
from games.models import (
    Attempt,
    ChainTaskState,
    DailyGameDifficulty,
    DailyResultProjection,
    DailyResultProjectionState,
    DailySolveTiming,
    Game,
    GameTaskGroup,
    HintAttempt,
    PlayerCompletedGame,
    PlayerStartedGame,
    ReplaySlot,
    Task,
    Team,
)

DAILY_RESET_GAME_IDS = tuple(
    definition.game_id for definition in DAILY_GAME_REGISTRY.all() if definition.capabilities.release_reset
)
CHAIN_TYPES = {
    'wall',
    'replacements_lines',
    *(definition.task_type for definition in DAILY_GAME_REGISTRY.all() if definition.task_type),
}
MYSQL_DEADLOCK_ERRNO = 1213
RESET_DEADLOCK_ATTEMPTS = 3

logger = logging.getLogger('games.daily_progress_reset')


def _empty_reset_result():
    return {
        'reset': False,
        'attempts': 0,
        'hint_attempts': 0,
        'timings': 0,
        'replay_slots': 0,
        'started': 0,
        'completed': 0,
        'projections': 0,
        'projection_states': 0,
        'chains': 0,
        'rechecked': False,
    }


def delete_progress_timing(*, game, task_group, team=None, user=None, anon_key=None, everyone=False):
    """Delete the timers (rows, sessions, event ledger) of a reset play.

    A progress reset that deletes attempts and completions must take the
    timer with it: a completed row left behind freezes the next play at
    0:00, and its event ledger would be replayed into the next completion.
    ``everyone`` clears every actor; otherwise exactly one actor shape.
    Replay timers go too, as the resets delete replay attempts as well.
    """
    from games.models import DailyTimingEvent

    if everyone:
        actor = {}
    elif team is not None:
        actor = {'team': team, 'user__isnull': True, 'anon_key__isnull': True}
    elif user is not None:
        actor = {'user': user, 'team__isnull': True, 'anon_key__isnull': True}
    elif anon_key:
        actor = {'anon_key': str(anon_key), 'team__isnull': True, 'user__isnull': True}
    else:
        return 0
    DailyTimingEvent.objects.filter(game=game, task_group=task_group, **actor).delete()
    deleted = DailySolveTiming.objects.filter(game=game, task_group=task_group, **actor).delete()[1].get(
        DailySolveTiming._meta.label, 0,
    )
    if deleted:
        from games.daily.timing.statistics import invalidate_daily_statistics

        game_id, task_group_id = game.pk, task_group.pk
        transaction.on_commit(lambda: invalidate_daily_statistics(game_id, task_group_id))
    return deleted


def _is_mysql_deadlock(exc):
    current = exc
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        args = getattr(current, 'args', None)
        if args:
            try:
                return int(args[0]) == MYSQL_DEADLOCK_ERRNO
            except (TypeError, ValueError):
                pass
        current = getattr(current, '__cause__', None)
    return False


def _actor_key(team_id, user_id, anon_key, replay_slot_id=None):
    return team_id, user_id, anon_key or None, replay_slot_id


def _actor_objects(keys):
    teams = Team.objects.in_bulk({key[0] for key in keys if key[0]})
    users = User.objects.in_bulk({key[1] for key in keys if key[1]})
    slots = ReplaySlot.objects.in_bulk({key[3] for key in keys if key[3]})
    for team_id, user_id, anon_key, replay_slot_id in keys:
        team = teams.get(team_id) if team_id else None
        user = users.get(user_id) if user_id else None
        slot = slots.get(replay_slot_id) if replay_slot_id else None
        if (team_id and team is None) or (user_id and user is None) or (replay_slot_id and slot is None):
            continue
        yield team, user, anon_key, slot


def _rebuild_chain(task, game, team, user, anon_key, replay_slot):
    from games.ops.workers.jobs.recheck import recheck_chain_task, recheck_word_salad_actor

    kwargs = dict(task=task, game=game, team=team, user=user, anon_key=anon_key,
                  replay_slot=replay_slot, notify=False)
    definition = get_daily_game(getattr(game, 'id', None))
    adapter_key = (
        definition.recheck_adapter_key
        if definition is not None and definition.recheck_adapter_key
        else 'chain'
    )
    if adapter_key == 'word_salad':
        recheck_word_salad_actor(**kwargs)
    elif adapter_key == 'chain':
        recheck_chain_task(**kwargs)
    else:
        raise KeyError('unknown daily recheck adapter: {}'.format(adapter_key))


def _has_postpublication_attempt(
    *, task_id, game, team, user, anon_key, replay_slot, published_at,
):
    return Attempt.manager.filter(
        task_id=task_id,
        game=game,
        team=team,
        user=user,
        anon_key=anon_key,
        replay_slot=replay_slot,
        time__gte=published_at,
    ).exists()


def _rebuild_projection_after_reset(game_id, task_group_id):
    """Rebuild the derived release projection after cleanup commits."""
    from games.daily.projection import refresh_daily_result_projection
    from games.models import Game, TaskGroup

    game = Game.objects.filter(pk=game_id).first()
    task_group = TaskGroup.objects.filter(pk=task_group_id).first()
    if game is None or task_group is None:
        return
    try:
        refresh_daily_result_projection(game, task_group)
    except Exception:
        logger.exception(
            'daily_progress_reset projection rebuild failed game=%s task_group=%s',
            game_id,
            task_group_id,
        )


@transaction.atomic
def reset_daily_release_progress(placement, *, now=None):
    """Delete official and replay attempts before publication and rebuild state."""
    now = now or timezone.now()
    # Lock only the placement row.  Joining ``game`` here makes MySQL's
    # SELECT ... FOR UPDATE lock the parent Game row as well.  Completion
    # holds DailySolveTiming while its PlayerCompletedGame insert performs an
    # implicit shared FK check on Game, which would reverse the lock order and
    # deadlock with this reset transaction.
    placement = GameTaskGroup.objects.select_for_update().get(pk=placement.pk)
    published_at = publish_at_for(placement.game, placement.number)
    if published_at is None or published_at > now:
        return _empty_reset_result()

    tasks = list(Task.objects.filter(task_group=placement.task_group))
    task_ids = [task.pk for task in tasks]
    if not task_ids:
        return _empty_reset_result()

    old_attempts = Attempt.manager.filter(
        game=placement.game, task_id__in=task_ids, time__lt=published_at,
    )
    old_hint_attempts = HintAttempt.objects.filter(
        hint__task_id__in=task_ids, time__lt=published_at,
    )
    stale_timing = DailySolveTiming.objects.filter(
        game=placement.game, task_group=placement.task_group,
        created_at__lt=published_at,
        updated_at__lt=published_at,
    )
    stale_started = PlayerStartedGame.objects.filter(
        game=placement.game, task_group=placement.task_group,
        started_at__lt=published_at,
    )
    stale_completed = PlayerCompletedGame.objects.filter(
        game=placement.game, task_group=placement.task_group,
        completed_at__lt=published_at,
    )
    stale_replay_slots = ReplaySlot.objects.filter(
        game=placement.game, task_group=placement.task_group,
        created_at__lt=published_at,
    )
    stale_states = ChainTaskState.objects.filter(
        game=placement.game, task_id__in=task_ids, updated_at__lt=published_at,
    )
    stale_projection = DailyResultProjection.objects.filter(
        game=placement.game, task_group=placement.task_group,
    )
    if not any(qs.exists() for qs in (
        old_attempts, old_hint_attempts, stale_timing, stale_started,
        stale_completed, stale_states, stale_replay_slots,
    )):
        return _empty_reset_result()

    # The canonical delete commits before the post-commit rebuild callback can
    # run. Invalidate the read model in this transaction so the old state can
    # never authorize a stale results page during that interval.
    from games.daily.projection import mark_projection_dirty
    mark_projection_dirty(placement.game, placement.task_group, full=True)

    chain_ids = {task.pk for task in tasks if task.task_type in CHAIN_TYPES}
    actors = defaultdict(set)
    for task_id, team_id, user_id, anon_key, replay_slot_id in old_attempts.values_list(
        'task_id', 'team_id', 'user_id', 'anon_key', 'replay_slot_id',
    ):
        if task_id in chain_ids:
            actors[task_id].add(_actor_key(team_id, user_id, anon_key, replay_slot_id))
    for task_id, team_id, user_id, anon_key, replay_slot_id in stale_states.values_list(
        'task_id', 'team_id', 'user_id', 'anon_key', 'replay_slot_id',
    ):
        if task_id in chain_ids:
            actors[task_id].add(_actor_key(team_id, user_id, anon_key, replay_slot_id))

    counts = {
        'attempts': old_attempts.count(),
        'hint_attempts': old_hint_attempts.count(),
        'timings': stale_timing.count(),
        'started': stale_started.count(),
        'completed': stale_completed.count(),
        'replay_slots': stale_replay_slots.count(),
        'projections': stale_projection.count(),
        'projection_states': DailyResultProjectionState.objects.filter(
            game=placement.game, task_group=placement.task_group,
        ).count(),
    }
    old_attempts.delete()
    old_hint_attempts.delete()
    stale_timing.delete()
    stale_started.delete()
    stale_completed.delete()
    # A replay is only valid while its official completion exists. Slots
    # created before publication belong to the accidental pre-release state
    # being reset; delete them so a stale session cannot suppress the timer.
    stale_replay_slots.delete()
    # Projections are derived. Keep the last committed projection visible
    # until the post-commit rebuild succeeds; never create a missing/empty
    # projection window inside the canonical cleanup transaction.
    DailyGameDifficulty.objects.filter(placement=placement).update(
        data_revision=F('data_revision') + 1, dirty=True,
    )
    transaction.on_commit(
        lambda game_id=placement.game_id, task_group_id=placement.task_group_id:
        _rebuild_projection_after_reset(game_id, task_group_id)
    )

    task_by_id = {task.pk: task for task in tasks}
    rebuilt = 0
    rechecked = False
    for task_id, actor_keys in actors.items():
        for team, user, anon_key, replay_slot in _actor_objects(actor_keys):
            ChainTaskState.objects.filter(
                task_id=task_id, game=placement.game,
                team=team, user=user, anon_key=anon_key, replay_slot=replay_slot,
            ).delete()
            if not _has_postpublication_attempt(
                task_id=task_id,
                game=placement.game,
                team=team,
                user=user,
                anon_key=anon_key,
                replay_slot=replay_slot,
                published_at=published_at,
            ):
                continue
            _rebuild_chain(task_by_id[task_id], placement.game, team, user, anon_key, replay_slot)
            rebuilt += 1
            rechecked = True
    return {
        'reset': True,
        **counts,
        'chains': rebuilt,
        'rechecked': rechecked,
    }


def reset_current_daily_release_progress(*, now=None, game_ids=DAILY_RESET_GAME_IDS):
    now = now or timezone.now()
    game_ids = tuple(game_ids) if game_ids else DAILY_RESET_GAME_IDS
    results = []
    for game in Game.objects.filter(project_id='sections', id__in=game_ids):
        if schedule_for(game.id) is None:
            continue
        number = current_number_for(game, now=now)
        placement = GameTaskGroup.objects.filter(game=game, number=str(number)).first() if number else None
        if placement is None:
            continue
        started_at = time.perf_counter()
        for attempt in range(1, RESET_DEADLOCK_ATTEMPTS + 1):
            try:
                result = reset_daily_release_progress(placement, now=now)
                break
            except OperationalError as exc:
                if not _is_mysql_deadlock(exc):
                    raise
                if attempt >= RESET_DEADLOCK_ATTEMPTS:
                    logger.warning(
                        'daily_progress_reset deadlock exhausted attempts=%s game=%s number=%s',
                        attempt,
                        game.id,
                        number,
                    )
                    result = None
                    break
                logger.warning(
                    'daily_progress_reset deadlock retry attempt=%s/%s game=%s number=%s',
                    attempt,
                    RESET_DEADLOCK_ATTEMPTS,
                    game.id,
                    number,
                )
        if result is None:
            continue
        logger.info(
            'daily_progress_reset finished game=%s number=%s published_at=%s '
            'duration_ms=%.1f reset=%s attempts=%s hint_attempts=%s timings=%s started=%s '
            'completed=%s projections=%s projection_states=%s chains=%s rechecked=%s',
            game.id,
            number,
            publish_at_for(game, number),
            (time.perf_counter() - started_at) * 1000.0,
            result.get('reset', False),
            result.get('attempts', 0),
            result.get('hint_attempts', 0),
            result.get('timings', 0),
            result.get('started', 0),
            result.get('completed', 0),
            result.get('projections', 0),
            result.get('projection_states', 0),
            result.get('chains', 0),
            result.get('rechecked', False),
        )
        if result['reset']:
            results.append({'game_id': game.id, 'number': str(number), **result})
    return results
