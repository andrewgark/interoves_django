"""Canonical completion transaction for normal gameplay requests.

Phase 1 deliberately does not introduce a coordinator table.  The existing
unique ``PlayerCompletedGame`` keys and replay ``run_id`` remain the
idempotency boundary.  The canonical lock order in this module is:

    authoritative final task state -> DailySolveTiming -> PlayerCompletedGame

Analytics, projections, notifications and cache invalidation are performed by
callers after this function returns successfully.
"""

from __future__ import annotations

import logging
import time

from django.db import OperationalError, transaction
from django.utils import timezone

from games.daily.ladder.tutorial.ladder import is_ladder_tutorial_task_group
from games.daily.timing import complete_daily_timing_in_transaction
from games.models import ChainTaskState, GameTaskGroup, PlayerCompletedGame
from games.ops.analytics.events import (
    _analytics_actor_kwargs,
    _ensure_completed_record,
    analytics_game_kind,
    game_instance_id_for_task_group,
    is_task_group_complete,
)
from games.realtime.db import is_mysql_retryable_lock_error, log_lock_retry
from games.site.session.replay import StaleReplayError

logger = logging.getLogger('games.completion_coordinator')


def _completed_without_timing_row_snapshot():
    return {
        'ok': True,
        'exists': False,
        'status': 'completed',
        'completed': True,
        'manually_paused': False,
        'is_authoritative': False,
        'accumulated_ms': 0,
        'committed_ms': 0,
        'frozen_ms': 0,
    }


def _actor_values(actor):
    if actor is None:
        return None
    if isinstance(actor, dict):
        return {
            'team': actor.get('team'),
            'user': actor.get('user'),
            'anon_key': actor.get('anon_key'),
        }
    return {
        'team': getattr(actor, 'team', None),
        'user': getattr(actor, 'user', None),
        'anon_key': getattr(actor, 'anon_key', None),
    }


def _lock_authoritative_state(*, task, game, actor, task_group, replay_slot, mode):
    """Reread the final chain state under the completion lock when present.

    The answer transaction has already committed this row.  Locking it again
    here makes the completion tail deterministic without taking a broad
    GameTaskGroup lock.  Non-chain tasks have no actor state row to lock here;
    their authoritative Task lock is already taken by ``check_attempt``.
    """
    if task is None or task.task_type not in {
        'raddle', 'replacements_lines', 'alphabetty', 'word_salad',
    }:
        return None
    game_mode = 'tournament' if mode == 'tournament' else 'general'
    filters = {
        'team': actor['team'],
        'user': actor['user'],
        'anon_key': actor['anon_key'],
        'task': task,
        'game': game,
        'game_mode': game_mode,
        'replay_slot': replay_slot,
    }
    return ChainTaskState.objects.select_for_update().filter(**filters).first()


def _complete_logical_game_once(
    *,
    actor,
    game,
    task_group,
    task=None,
    replay_slot=None,
    run_id=None,
    analytics_user=None,
    result=PlayerCompletedGame.RESULT_SOLVED,
    mode='general',
    source='task_completion',
    timing_expected=True,
    now=None,
):
    """Atomically finalize one already-persisted logical game completion.

    ``check_attempt`` remains responsible for persisting the answer.  This
    function owns the canonical completion tail after that commit: completion
    verification, timing freeze, official completion row, or replay status.
    """
    actor = _actor_values(actor)
    if actor is None or task_group is None or game is None:
        return None
    if sum(value is not None and value != '' for value in actor.values()) != 1:
        return None
    if replay_slot is not None:
        if run_id is None or str(replay_slot.run_id) != str(run_id):
            raise StaleReplayError()
    elif run_id is not None:
        raise StaleReplayError()

    game_kind = analytics_game_kind(game)
    if not game_kind:
        return None
    if is_ladder_tutorial_task_group(task_group):
        # The tutorial is solved on the real page but is not a played game:
        # no timing, completion record, streak or analytics goal.
        return None
    now = now or timezone.now()
    timing_phases = {}
    started = time.perf_counter()
    transaction_started = None
    record = None
    created = False
    timing = None
    replay_completed = False
    try:
        with transaction.atomic():
            transaction_started = time.perf_counter()
            _lock_authoritative_state(
                task=task,
                game=game,
                actor=actor,
                task_group=task_group,
                replay_slot=replay_slot,
                mode=mode,
            )
            if not is_task_group_complete(
                task_group=task_group,
                game=game,
                team=actor['team'],
                user=actor['user'],
                anon_key=actor['anon_key'],
                mode=mode,
                replay_slot=replay_slot,
            ):
                return None

            if replay_slot is not None:
                updated = type(replay_slot).objects.filter(
                    pk=replay_slot.pk,
                    run_id=replay_slot.run_id,
                    status__in=('active', 'completed'),
                ).exclude(status='completed').update(
                    status='completed',
                    updated_at=now,
                )
                replay_completed = bool(updated) or type(replay_slot).objects.filter(
                    pk=replay_slot.pk,
                    run_id=replay_slot.run_id,
                    status='completed',
                ).exists()
            else:
                timing = complete_daily_timing_in_transaction(
                    game=game,
                    task_group=task_group,
                    team=actor['team'],
                    user=actor['user'],
                    anon_key=actor['anon_key'],
                    replay_slot=None,
                    now=now,
                    timing_phases=timing_phases,
                    create_unknown_if_missing=timing_expected,
                )
                if timing is None:
                    timing = _completed_without_timing_row_snapshot()
                analytics_actor = _analytics_actor_kwargs(
                    analytics_user=analytics_user,
                    user=actor['user'],
                    anon_key=actor['anon_key'],
                )
                if analytics_actor is None or task is None:
                    return None
                instance_id = game_instance_id_for_task_group(game, task_group)
                lookup = dict(analytics_actor, game_instance_id=instance_id)
                # Existing rows are locked before reread/update.  First
                # insert races remain protected by the existing unique index
                # and create_or_reread_analytics_row fallback.
                PlayerCompletedGame.objects.select_for_update().filter(
                    **lookup,
                ).first()
                record, created = _ensure_completed_record(
                    **analytics_actor,
                    game=game,
                    task=task,
                    game_kind=game_kind,
                    result=result,
                    is_backfilled=False,
                    source=source,
                    mode=mode,
                    completion_team=actor['team'],
                    completion_user=actor['user'],
                    completion_anon_key=actor['anon_key'],
                    _group_is_complete=True,
                )
                if record is None:
                    return None
    finally:
        total_ms = (time.perf_counter() - started) * 1000.0
        tx_ms = (
            (time.perf_counter() - transaction_started) * 1000.0
            if transaction_started is not None else 0.0
        )
        logger.info(
            'completion_coordinator_timing total_ms=%.1f transaction_ms=%.1f '
            'timing_lock_ms=%.1f duplicate=%s replay=%s source=%s',
            total_ms,
            tx_ms,
            timing_phases.get('timing_lock_ms', 0.0),
            bool(record is not None and not created),
            replay_slot is not None,
            source,
        )

    return {
        'record': record,
        'created': created,
        'timing': timing,
        'replay_completed': replay_completed,
        'replay': replay_slot is not None,
    }


# A completion that reaches the server this long after the page last spoke
# to the timer was queued on the page (offline play, a frozen tab, the salad
# outbox sent on the next visit): the timer had nothing it could credit, which
# is not a timer fault worth an admin alert.
LATE_DELIVERY_GAP_SECONDS = 30 * 60
# A live page talks to the timer at least every heartbeat. Moves the page
# queued while out of reach (a ladder played on its offline pack) arrive in
# one burst when a later page sends the queue: when even the first move lands
# this long after the timer last heard from the page, none was played live
# (2026-12-18, ladder 164: start, then 12 moves in 3 s, 21 min later).
QUEUED_MOVES_GAP_SECONDS = 10 * 60


def _completion_delivered_late(actor, game, task_group, now=None) -> bool:
    from games.daily.timing.session import ACTION_COMPLETE
    from games.models import Attempt
    from games.models.daily import DailyTimingEvent

    values = _actor_values(actor) or {}
    if values.get('team') is not None:
        actor_filter = {'team': values['team']}
    elif values.get('user') is not None:
        actor_filter = {'user': values['user']}
    elif values.get('anon_key'):
        actor_filter = {'anon_key': values['anon_key']}
    else:
        return False
    last_contact = DailyTimingEvent.objects.filter(
        game=game, task_group=task_group, replay_slot__isnull=True, **actor_filter,
    ).exclude(action=ACTION_COMPLETE).order_by('-occurred_at').values_list(
        'occurred_at', flat=True,
    ).first()
    if last_contact is None:
        return False
    gap = ((now or timezone.now()) - last_contact).total_seconds()
    if gap < QUEUED_MOVES_GAP_SECONDS:
        return False
    reason = 'late_delivery'
    if gap < LATE_DELIVERY_GAP_SECONDS:
        first_move = Attempt.manager.in_task_group(task_group).filter(
            game=game, replay_slot__isnull=True, time__gt=last_contact, **actor_filter,
        ).order_by('time').values_list('time', flat=True).first()
        if first_move is None or (first_move - last_contact).total_seconds() < QUEUED_MOVES_GAP_SECONDS:
            return False
        reason = 'queued_moves'
    logger.info(
        'zero_duration_completion_%s game=%s task_group=%s gap_s=%d',
        reason, getattr(game, 'pk', game), getattr(task_group, 'pk', task_group), int(gap),
    )
    return True


def complete_logical_game(
    *,
    actor,
    game,
    task_group,
    task=None,
    replay_slot=None,
    run_id=None,
    analytics_user=None,
    result=PlayerCompletedGame.RESULT_SOLVED,
    mode='general',
    source='task_completion',
    timing_expected=True,
    now=None,
):
    """Finalize completion, retrying the whole transaction on MySQL locks.

    A lock timeout invalidates the current transaction.  Therefore the retry
    is deliberately around the complete coordinator call, never around an
    individual query.  The completion row and timing update are idempotent,
    so a retry is safe after another actor won the race.
    """
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            result_data = _complete_logical_game_once(
                actor=actor,
                game=game,
                task_group=task_group,
                task=task,
                replay_slot=replay_slot,
                run_id=run_id,
                analytics_user=analytics_user,
                result=result,
                mode=mode,
                source=source,
                timing_expected=timing_expected,
                now=now,
            )
            if result_data and replay_slot is None and timing_expected:
                timing_data = result_data.get('timing') or {}
                frozen_ms = timing_data.get('frozen_ms')
                if (
                    timing_data.get('exists') and frozen_ms is not None and int(frozen_ms) == 0
                    # Draft offers have no placement: an author previewing
                    # their own draft is not a player's broken timer.
                    and GameTaskGroup.objects.filter(game=game, task_group=task_group).exists()
                    and not _completion_delivered_late(actor, game, task_group, now)
                ):
                    from games.ops.telegram.bot.notify import notify_admin_zero_duration_completion

                    notify_admin_zero_duration_completion(
                        game=game,
                        task_group=task_group,
                        actor=actor,
                        timing=result_data.get('timing'),
                        completion=result_data,
                    )
            return result_data
        except OperationalError as exc:
            if not is_mysql_retryable_lock_error(exc) or attempt >= attempts:
                raise
            log_lock_retry(
                logger,
                label='completion source={}'.format(source),
                attempt=attempt,
                max_attempts=attempts,
                exc=exc,
            )
