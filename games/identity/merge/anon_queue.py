"""Durable anonymous-profile merge queue.

The queue deliberately uses MySQL as its coordination layer.  EB runs the
minute command on every instance; row leases and fencing tokens make that
safe without turning Redis into a task broker.
"""

from __future__ import annotations

import logging
import socket
import time
import uuid
from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from games.daily.completion.targeted_completion_reconciliation import completion_pairs_for_actor
from games.identity.merge.anon_steps import (
    ANON_MIGRATION_STEPS,
    anon_migration_counts,
    migrate_anon_history_step,
)
from games.models import (
    AnonAccountClaim,
    AnonymousMergeJob,
    AnonymousMergeReconcileItem,
    Attempt,
    ChainTaskState,
    HiddenAnonKey,
    PlayerCompletedGame,
    StatisticsEvent,
)

logger = logging.getLogger('application')

MERGE_LEASE = timedelta(minutes=2)
RECONCILE_ITEM_LEASE = timedelta(minutes=2)
MAX_JOB_ATTEMPTS = 8
MAX_ITEM_ATTEMPTS = 5
JOB_BATCH_SIZE = 5
LATE_SWEEP_BATCHES_PER_STEP = 20
MERGE_EVENT_RETRY_AFTER = timedelta(minutes=5)
MOVE_STEPS = tuple(step for step in ANON_MIGRATION_STEPS if step not in ('prepare', 'reconcile', 'finish'))


def _retry_delay(attempt_count):
    return timedelta(seconds=min(900, 15 * (2 ** max(0, int(attempt_count) - 1))))


def _due_query(queryset, now):
    return queryset.filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))


def _lock_queryset(queryset):
    if not connection.features.has_select_for_update:
        return queryset
    kwargs = {}
    if connection.features.has_select_for_update_skip_locked:
        kwargs['skip_locked'] = True
    return queryset.select_for_update(**kwargs)


def _job_stage_progress(job):
    if job.status == AnonymousMergeJob.STATUS_COMPLETED:
        return 100
    if job.stage == AnonymousMergeJob.STAGE_ANALYZING:
        return 0
    if job.stage == AnonymousMergeJob.STAGE_MOVING:
        total = max(1, len(MOVE_STEPS))
        done = MOVE_STEPS.index(job.move_step) if job.move_step in MOVE_STEPS else 0
        return min(35, int(5 + 30 * done / total))
    if job.stage == AnonymousMergeJob.STAGE_RECONCILING:
        total = max(1, job.total_reconciliation_units)
        return min(95, 35 + int(60 * job.completed_reconciliation_units / total))
    return 98


def serialize_merge_job(job):
    return {
        'id': str(job.id),
        'status': job.status,
        'stage': job.stage,
        'total_submissions': job.total_submissions,
        'moved_submissions': job.moved_submissions,
        **(job.moved_counts or {}),
        'total_reconciliation_units': job.total_reconciliation_units,
        'completed_reconciliation_units': job.completed_reconciliation_units,
        'attempt_count': job.attempt_count,
        'progress': _job_stage_progress(job),
        'error': 'merge_failed' if job.status == AnonymousMergeJob.STATUS_FAILED else '',
    }


@transaction.atomic
def enqueue_anonymous_merge(user, anon_key):
    """Claim the source identity and create/reuse a durable merge job."""
    if HiddenAnonKey.objects.select_for_update().filter(anon_key=anon_key).exists():
        return None, 'hidden_anon'

    claim = AnonAccountClaim.objects.select_for_update().filter(anon_key=anon_key).first()
    if claim is not None and claim.user_id != user.pk:
        return None, 'claimed_elsewhere'
    if claim is None:
        counts = anon_migration_counts(anon_key)
        if not any(counts.values()):
            return None, 'empty'
        try:
            with transaction.atomic():
                claim = AnonAccountClaim.objects.create(anon_key=anon_key, user=user)
        except IntegrityError:
            claim = AnonAccountClaim.objects.select_for_update().get(anon_key=anon_key)
            if claim.user_id != user.pk:
                return None, 'claimed_elsewhere'

    job = AnonymousMergeJob.objects.select_for_update().filter(anon_key=anon_key).first()
    if job is None:
        try:
            with transaction.atomic():
                job = AnonymousMergeJob.objects.create(
                    anon_key=anon_key,
                    user=user,
                    move_step=MOVE_STEPS[0],
                )
        except IntegrityError:
            job = AnonymousMergeJob.objects.select_for_update().get(anon_key=anon_key)
    elif job.user_id != user.pk:
        return None, 'claimed_elsewhere'
    elif job.status == AnonymousMergeJob.STATUS_FAILED:
        job.status = AnonymousMergeJob.STATUS_PENDING
        job.next_attempt_at = timezone.now()
        job.last_error = ''
        job.save(update_fields=['status', 'next_attempt_at', 'last_error', 'updated_at'])
        _reset_unfinished_reconcile_items(job)
    from games.identity.merge.events import schedule_anonymous_merge_event
    schedule_anonymous_merge_event(job.pk)
    return job, 'ok'


def active_merge_job_for_user(user):
    return AnonymousMergeJob.objects.filter(
        user=user,
        status__in=(
            AnonymousMergeJob.STATUS_PENDING,
            AnonymousMergeJob.STATUS_RUNNING,
            AnonymousMergeJob.STATUS_FAILED,
        ),
    ).order_by('-created_at').first()


@transaction.atomic
def retry_merge_job(user, job_id):
    job = AnonymousMergeJob.objects.select_for_update().filter(pk=job_id, user=user).first()
    if job is None or job.status != AnonymousMergeJob.STATUS_FAILED:
        return None
    job.status = AnonymousMergeJob.STATUS_PENDING
    job.last_error = ''
    job.next_attempt_at = timezone.now()
    job.attempt_count = 0
    job.claim_token = None
    job.claimed_until = None
    job.save(update_fields=[
        'status', 'last_error', 'next_attempt_at', 'attempt_count',
        'claim_token', 'claimed_until', 'updated_at',
    ])
    _reset_unfinished_reconcile_items(job)
    from games.identity.merge.events import schedule_anonymous_merge_event
    schedule_anonymous_merge_event(job.pk)
    return job


def _reset_unfinished_reconcile_items(job):
    """Make a failed job's unfinished units eligible for a fresh retry."""
    job.reconcile_items.exclude(
        status=AnonymousMergeReconcileItem.STATUS_COMPLETED,
    ).update(
        status=AnonymousMergeReconcileItem.STATUS_PENDING,
        attempt_count=0,
        last_error='',
        claim_token=None,
        claimed_until=None,
        next_attempt_at=None,
        completed_at=None,
        updated_at=timezone.now(),
    )


def claim_next_merge_job(*, now=None, worker='cron'):
    now = now or timezone.now()
    due = _due_query(
        AnonymousMergeJob.objects.filter(
            Q(status=AnonymousMergeJob.STATUS_PENDING)
            | Q(status=AnonymousMergeJob.STATUS_RUNNING, claimed_until__lte=now),
        ),
        now,
    ).order_by('created_at')
    with transaction.atomic():
        candidates = list(_lock_queryset(due)[:20])
        from games.identity.merge.events import merge_event_owned
        job = next((candidate for candidate in candidates if not merge_event_owned(candidate.pk)), None)
        if job is None:
            return None
        token = uuid.uuid4()
        job.status = AnonymousMergeJob.STATUS_RUNNING
        job.claim_token = token
        job.claimed_until = now + MERGE_LEASE
        job.attempt_count += 1
        job.started_at = job.started_at or now
        job.next_attempt_at = None
        job.save(update_fields=[
            'status', 'claim_token', 'claimed_until', 'attempt_count',
            'started_at', 'next_attempt_at', 'updated_at',
        ])
    logger.info(
        'anonymous merge claimed job=%s worker=%s host=%s stage=%s attempt=%s',
        job.id, worker, socket.gethostname(), job.stage, job.attempt_count,
    )
    return job, token


def publish_unmarked_due_merge_jobs(*, limit=5, now=None):
    """Send due merge events and recover continuations lost from the broker.

    A recent event marker means another message is expected and is left alone.
    Once a pending/expired job has been quiet for the retry window, the marker
    is no longer trusted and the event is republished. The named runner still
    fences duplicate deliveries with the database lease.
    """
    from games.identity.merge.events import merge_event_owned, publish_anonymous_merge_event

    now = now or timezone.now()
    stale_at = now - MERGE_EVENT_RETRY_AFTER
    published = 0
    due = _due_query(
        AnonymousMergeJob.objects.filter(
            Q(status=AnonymousMergeJob.STATUS_PENDING)
            | Q(status=AnonymousMergeJob.STATUS_RUNNING, claimed_until__lte=now),
        ),
        now,
    ).order_by('created_at')[:50]
    for job in due:
        if published >= limit:
            break
        if merge_event_owned(job.pk) and job.updated_at > stale_at:
            continue
        if publish_anonymous_merge_event(job.pk):
            published += 1
    return published


def _release_for_event_chain(job, token):
    """Drop the lease after one batch so the follow-up message can claim it."""
    from games.identity.merge.events import events_enabled, mark_merge_event

    job.refresh_from_db()
    if not events_enabled():
        return job
    if job.status in (
        AnonymousMergeJob.STATUS_COMPLETED,
        AnonymousMergeJob.STATUS_FAILED,
    ):
        return job
    mark_merge_event(job.pk)
    released = AnonymousMergeJob.objects.filter(pk=job.pk, claim_token=token).update(
        status=AnonymousMergeJob.STATUS_PENDING,
        claim_token=None,
        claimed_until=None,
    )
    if released:
        job.refresh_from_db()
    return job


def _renew_job(job, token):
    return AnonymousMergeJob.objects.filter(
        pk=job.pk, status=AnonymousMergeJob.STATUS_RUNNING, claim_token=token,
    ).update(claimed_until=timezone.now() + MERGE_LEASE)


def _record_job_failure(job, token, exc, *, duration_ms=None):
    message = '{}: {}'.format(exc.__class__.__name__, exc)[:2000]
    exhausted = job.attempt_count >= MAX_JOB_ATTEMPTS
    updates = {
        'status': AnonymousMergeJob.STATUS_FAILED if exhausted else AnonymousMergeJob.STATUS_PENDING,
        'last_error': message,
        'next_attempt_at': None if exhausted else timezone.now() + _retry_delay(job.attempt_count),
        'claim_token': None,
        'claimed_until': None,
    }
    updated = AnonymousMergeJob.objects.filter(pk=job.pk, claim_token=token).update(**updates)
    if exhausted and updated:
        from games.ops.telegram.bot.notify import notify_admin_merge_job_failed

        step = job.move_step or job.stage
        transaction.on_commit(lambda: notify_admin_merge_job_failed(
            kind='anonymous', job_id=job.pk, user_id=job.user_id, error=message, step=step,
        ))
    logger.exception(
        'profile merge failed merge_kind=anonymous job_id=%s exhausted=%s '
        'error_type=%s duration_ms=%s',
        job.id, exhausted, exc.__class__.__name__,
        '%.1f' % duration_ms if duration_ms is not None else 'unknown',
    )


def _analyze(job, token):
    started = time.perf_counter()
    now = timezone.now()
    with transaction.atomic():
        locked = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
        if locked.claim_token != token or locked.status != AnonymousMergeJob.STATUS_RUNNING:
            return False
        counts = anon_migration_counts(locked.anon_key)
        pairs = sorted(completion_pairs_for_actor(anon_key=locked.anon_key))
        AnonymousMergeReconcileItem.objects.bulk_create([
            AnonymousMergeReconcileItem(job=locked, game_id=game_id, task_group_id=task_group_id)
            for game_id, task_group_id in pairs
        ], ignore_conflicts=True)
        total_pairs = AnonymousMergeReconcileItem.objects.filter(job=locked).count()
        locked.total_submissions = counts.get('attempts', 0)
        locked.total_reconciliation_units = total_pairs
        locked.stage = AnonymousMergeJob.STAGE_MOVING
        locked.move_step = MOVE_STEPS[0]
        locked.claimed_until = now + MERGE_LEASE
        locked.save(update_fields=[
            'total_submissions', 'total_reconciliation_units', 'stage', 'move_step',
            'claimed_until', 'updated_at',
        ])
    logger.info(
        'profile merge stage_completed merge_kind=anonymous job_id=%s '
        'stage=analyzing duration_ms=%.1f total_submissions=%s '
        'reconciliation_units=%s',
        job.id, (time.perf_counter() - started) * 1000,
        locked.total_submissions, locked.total_reconciliation_units,
    )
    return True


def _add_moved_counts(locked, result):
    if result.get('moved'):
        locked.moved_submissions += int(result['moved'] or 0)
    moved_counts = dict(locked.moved_counts or {})
    for key, value in result.items():
        if key.startswith('moved_') or key == 'moved':
            moved_counts[key] = moved_counts.get(key, 0) + int(value or 0)
    locked.moved_counts = moved_counts


def _move_one_step(job, token):
    started = time.perf_counter()
    if not _renew_job(job, token):
        return False
    result = migrate_anon_history_step(job.user, job.anon_key, job.move_step)
    with transaction.atomic():
        locked = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
        if locked.claim_token != token or locked.status != AnonymousMergeJob.STATUS_RUNNING:
            return False
        _add_moved_counts(locked, result)
        if not result.get('complete', True):
            locked.claimed_until = timezone.now() + MERGE_LEASE
            locked.save(update_fields=['moved_submissions', 'moved_counts', 'claimed_until', 'updated_at'])
            logger.info(
                'profile merge stage_completed merge_kind=anonymous job_id=%s '
                'stage=moving move_step=%s complete=false duration_ms=%.1f '
                'moved=%s',
                job.id, job.move_step, (time.perf_counter() - started) * 1000,
                result.get('moved', 0),
            )
            return True
        next_index = MOVE_STEPS.index(job.move_step) + 1
        if next_index >= len(MOVE_STEPS):
            locked.stage = AnonymousMergeJob.STAGE_RECONCILING
            locked.move_step = ''
        else:
            locked.move_step = MOVE_STEPS[next_index]
        locked.claimed_until = timezone.now() + MERGE_LEASE
        locked.save(update_fields=['moved_submissions', 'moved_counts', 'stage', 'move_step', 'claimed_until', 'updated_at'])
    logger.info(
        'profile merge stage_completed merge_kind=anonymous job_id=%s '
        'stage=moving move_step=%s complete=true duration_ms=%.1f moved=%s',
        job.id, job.move_step, (time.perf_counter() - started) * 1000,
        result.get('moved', 0),
    )
    return True


def _claim_reconcile_item(job, token):
    now = timezone.now()
    due = _due_query(
        AnonymousMergeReconcileItem.objects.filter(job=job).filter(
            Q(status=AnonymousMergeReconcileItem.STATUS_PENDING)
            | Q(status=AnonymousMergeReconcileItem.STATUS_RUNNING, claimed_until__lte=now)
            | Q(status=AnonymousMergeReconcileItem.STATUS_FAILED, attempt_count__lt=MAX_ITEM_ATTEMPTS),
        ),
        now,
    ).order_by('id')
    with transaction.atomic():
        item = _lock_queryset(due).first()
        if item is None:
            return None
        token = uuid.uuid4()
        item.status = AnonymousMergeReconcileItem.STATUS_RUNNING
        item.claim_token = token
        item.claimed_until = now + RECONCILE_ITEM_LEASE
        item.attempt_count += 1
        item.next_attempt_at = None
        item.save(update_fields=['status', 'claim_token', 'claimed_until', 'attempt_count', 'next_attempt_at', 'updated_at'])
    return item, token


def _reconcile_one(job, job_token):
    started = time.perf_counter()
    claimed = _claim_reconcile_item(job, job_token)
    if claimed is None:
        return False
    item, item_token = claimed
    try:
        from games.daily.completion.targeted_completion_reconciliation import reconcile_task_group_actors
        from games.daily.projection import mark_projection_dirty
        from games.models import Game, TaskGroup

        with transaction.atomic():
            current_job = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
            if current_job.claim_token != job_token or current_job.status != AnonymousMergeJob.STATUS_RUNNING:
                return False
            game = Game.objects.filter(pk=item.game_id, project_id='sections').first()
            task_group = TaskGroup.objects.filter(pk=item.task_group_id).first()
            if game is not None and task_group is not None:
                transaction.on_commit(
                    lambda game=game, task_group=task_group:
                    mark_projection_dirty(game, task_group, full=True),
                )
            reconcile_task_group_actors(
                game_id=item.game_id,
                task_group_id=item.task_group_id,
                actor_keys={(None, job.user_id, None), (None, None, job.anon_key)},
                include_group_actors=False,
            )
            updated = AnonymousMergeReconcileItem.objects.filter(
                pk=item.pk, status=AnonymousMergeReconcileItem.STATUS_RUNNING, claim_token=item_token,
            ).update(
                status=AnonymousMergeReconcileItem.STATUS_COMPLETED,
                completed_at=timezone.now(),
                claimed_until=None,
                claim_token=None,
                last_error='',
            )
            if updated:
                current_job.completed_reconciliation_units = AnonymousMergeReconcileItem.objects.filter(
                    job=current_job, status=AnonymousMergeReconcileItem.STATUS_COMPLETED,
                ).count()
                current_job.claimed_until = timezone.now() + MERGE_LEASE
                current_job.save(update_fields=['completed_reconciliation_units', 'claimed_until', 'updated_at'])
        logger.info(
            'profile merge stage_completed merge_kind=anonymous job_id=%s '
            'stage=reconciling item_id=%s duration_ms=%.1f',
            job.id, item.id, (time.perf_counter() - started) * 1000,
        )
        return True
    except Exception as exc:
        message = '{}: {}'.format(exc.__class__.__name__, exc)[:2000]
        exhausted = item.attempt_count >= MAX_ITEM_ATTEMPTS
        AnonymousMergeReconcileItem.objects.filter(pk=item.pk, claim_token=item_token).update(
            status=AnonymousMergeReconcileItem.STATUS_FAILED if exhausted else AnonymousMergeReconcileItem.STATUS_PENDING,
            last_error=message,
            next_attempt_at=None if exhausted else timezone.now() + _retry_delay(item.attempt_count),
            claimed_until=None,
            claim_token=None,
        )
        logger.exception(
            'profile merge failed merge_kind=anonymous job_id=%s stage=reconciling '
            'item_id=%s exhausted=%s error_type=%s duration_ms=%.1f',
            job.id, item.id, exhausted, exc.__class__.__name__,
            (time.perf_counter() - started) * 1000,
        )
        return True


def _late_guest_pairs(anon_key):
    """Game/task-group pairs of guest rows that are still unmoved."""
    actor = {'anon_key': anon_key, 'user__isnull': True, 'team__isnull': True}
    pairs = set(Attempt.manager.filter(**actor).values_list('game_id', 'task__task_group_id'))
    pairs.update(ChainTaskState.objects.filter(**actor).values_list('game_id', 'task__task_group_id'))
    pairs.update(PlayerCompletedGame.objects.filter(**actor).values_list('game_id', 'task_group_id'))
    return {(game_id, group_id) for game_id, group_id in pairs if game_id and group_id}


def _sweep_late_guest_rows(job, token, remaining):
    """Move guest rows that appeared after their move step had already run.

    The guest key stays usable while the job runs: a second tab, a raddle
    autosave or a batch recheck listed before the login can still write as
    the guest.  Run the idempotent move steps once more instead of failing the
    whole merge; their pairs are reconciled again before finalizing.

    Returns False when the lease was lost.
    """
    started = time.perf_counter()
    if not _renew_job(job, token):
        return False
    pairs = _late_guest_pairs(job.anon_key)
    totals = {}
    for step in MOVE_STEPS:
        for _ in range(LATE_SWEEP_BATCHES_PER_STEP):
            result = migrate_anon_history_step(job.user, job.anon_key, step)
            for key, value in result.items():
                if key.startswith('moved_') or key == 'moved':
                    totals[key] = totals.get(key, 0) + int(value or 0)
            if result.get('complete', True):
                break
    with transaction.atomic():
        locked = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
        if locked.claim_token != token or locked.status != AnonymousMergeJob.STATUS_RUNNING:
            return False
        _add_moved_counts(locked, totals)
        if pairs:
            AnonymousMergeReconcileItem.objects.bulk_create([
                AnonymousMergeReconcileItem(job=locked, game_id=game_id, task_group_id=task_group_id)
                for game_id, task_group_id in sorted(pairs)
            ], ignore_conflicts=True)
            pair_filter = Q()
            for game_id, task_group_id in pairs:
                pair_filter |= Q(game_id=game_id, task_group_id=task_group_id)
            AnonymousMergeReconcileItem.objects.filter(job=locked).filter(pair_filter).update(
                status=AnonymousMergeReconcileItem.STATUS_PENDING,
                attempt_count=0,
                last_error='',
                claim_token=None,
                claimed_until=None,
                next_attempt_at=None,
                completed_at=None,
                updated_at=timezone.now(),
            )
            locked.total_reconciliation_units = AnonymousMergeReconcileItem.objects.filter(job=locked).count()
            locked.completed_reconciliation_units = AnonymousMergeReconcileItem.objects.filter(
                job=locked, status=AnonymousMergeReconcileItem.STATUS_COMPLETED,
            ).count()
            locked.stage = AnonymousMergeJob.STAGE_RECONCILING
        locked.claimed_until = timezone.now() + MERGE_LEASE
        locked.save(update_fields=[
            'moved_submissions', 'moved_counts', 'total_reconciliation_units',
            'completed_reconciliation_units', 'stage', 'claimed_until', 'updated_at',
        ])
    logger.warning(
        'profile merge late_guest_rows merge_kind=anonymous job_id=%s remaining=%s '
        'moved=%s pairs=%s duration_ms=%.1f',
        job.id, {key: value for key, value in remaining.items() if value}, totals,
        len(pairs), (time.perf_counter() - started) * 1000,
    )
    return True


def _finalize(job, token):
    started = time.perf_counter()
    remaining = anon_migration_counts(job.anon_key)
    if any(remaining.values()):
        if not _sweep_late_guest_rows(job, token, remaining):
            return False
        job.refresh_from_db()
        if job.stage != AnonymousMergeJob.STAGE_FINALIZING:
            # Reconcile the late rows' pairs first; finalizing comes after.
            return False
    with transaction.atomic():
        locked = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
        if locked.claim_token != token or locked.status != AnonymousMergeJob.STATUS_RUNNING:
            return False
        remaining = anon_migration_counts(locked.anon_key)
        if any(remaining.values()):
            raise RuntimeError('anonymous source still has rows: {}'.format(remaining))
        moved_any = any(int(value or 0) for value in (locked.moved_counts or {}).values())
        if not locked.event_recorded and (moved_any or locked.total_submissions):
            event_counts = dict(locked.moved_counts or {})
            event_counts.pop('moved', None)
            StatisticsEvent.record(
                StatisticsEvent.KIND_ANON_ATTEMPTS_MIGRATED,
                user=locked.user,
                anon_key=locked.anon_key,
                moved=locked.moved_submissions,
                reconciliation_units=locked.total_reconciliation_units,
                **event_counts,
            )
        locked.status = AnonymousMergeJob.STATUS_COMPLETED
        locked.stage = AnonymousMergeJob.STAGE_FINALIZING
        locked.event_recorded = True
        locked.claim_token = None
        locked.claimed_until = None
        locked.completed_at = timezone.now()
        locked.completed_reconciliation_units = locked.total_reconciliation_units
        locked.save(update_fields=[
            'status', 'stage', 'event_recorded', 'claim_token', 'claimed_until',
            'completed_at', 'completed_reconciliation_units', 'updated_at',
        ])
    logger.info(
        'profile merge completed merge_kind=anonymous job_id=%s user_id=%s '
        'moved_submissions=%s reconciliation_units=%s finalize_duration_ms=%.1f '
        'total_duration_ms=%.1f',
        locked.id, locked.user_id, locked.moved_submissions, locked.total_reconciliation_units,
        (time.perf_counter() - started) * 1000,
        max(0.0, (timezone.now() - locked.started_at).total_seconds() * 1000)
        if locked.started_at else 0.0,
    )
    logger.info(
        'auth_account_claim_completed job=%s user_id=%s moved_submissions=%s reconciliation=%s',
        locked.id, locked.user_id, locked.moved_submissions, locked.total_reconciliation_units,
    )
    return True


def process_merge_job(job, token, *, max_operations=JOB_BATCH_SIZE):
    """Advance one claimed job by bounded, independently committed units."""
    started = time.perf_counter()
    try:
        _advance_merge_job(job, token, max_operations=max_operations)
    except Exception as exc:
        _record_job_failure(job, token, exc, duration_ms=(time.perf_counter() - started) * 1000)
        return
    # Every claim bumps attempt_count, and a guest with a long history needs
    # dozens of claims.  Count only consecutive failed batches, otherwise the
    # first error near the end of a big merge is already "exhausted".
    AnonymousMergeJob.objects.filter(pk=job.pk, claim_token=token).exclude(
        attempt_count=0,
    ).update(attempt_count=0)


def _advance_merge_job(job, token, *, max_operations):
    operations = 0
    while operations < max_operations:
        job.refresh_from_db()
        if job.claim_token != token or job.status != AnonymousMergeJob.STATUS_RUNNING:
            return
        if job.stage == AnonymousMergeJob.STAGE_ANALYZING:
            _analyze(job, token)
        elif job.stage == AnonymousMergeJob.STAGE_MOVING:
            _move_one_step(job, token)
        elif job.stage == AnonymousMergeJob.STAGE_RECONCILING:
            if _reconcile_one(job, token):
                operations += 1
                continue
            exhausted = job.reconcile_items.filter(
                status=AnonymousMergeReconcileItem.STATUS_FAILED,
                attempt_count__gte=MAX_ITEM_ATTEMPTS,
            ).exists()
            retryable = job.reconcile_items.filter(
                Q(status=AnonymousMergeReconcileItem.STATUS_PENDING)
                | Q(status=AnonymousMergeReconcileItem.STATUS_RUNNING, claimed_until__lte=timezone.now())
                | Q(status=AnonymousMergeReconcileItem.STATUS_FAILED, attempt_count__lt=MAX_ITEM_ATTEMPTS),
            ).exists()
            if exhausted:
                raise RuntimeError('reconciliation retry limit exhausted')
            if retryable:
                return
            with transaction.atomic():
                locked = AnonymousMergeJob.objects.select_for_update().get(pk=job.pk)
                locked.stage = AnonymousMergeJob.STAGE_FINALIZING
                locked.save(update_fields=['stage', 'updated_at'])
        elif job.stage == AnonymousMergeJob.STAGE_FINALIZING:
            _finalize(job, token)
            return
        operations += 1


def run_named_merge_job(job_id, *, worker='identity'):
    """Advance one job by id. Does not scan the queue or steal a live lease.

    Domain backoff stays on the row. A message for a job that is waiting,
    finished, or already leased is acknowledged without another claim.
    """
    now = timezone.now()
    try:
        parsed_id = uuid.UUID(str(job_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError('invalid job_id') from exc
    with transaction.atomic():
        job = AnonymousMergeJob.objects.select_for_update().filter(pk=parsed_id).first()
        if job is None:
            return {'status': 'missing'}
        if job.status == AnonymousMergeJob.STATUS_COMPLETED:
            return {'status': 'completed'}
        if job.status == AnonymousMergeJob.STATUS_FAILED:
            return {'status': 'failed'}
        if (
            job.status == AnonymousMergeJob.STATUS_RUNNING
            and job.claimed_until
            and job.claimed_until > now
        ):
            return {'status': 'skipped_locked'}
        if job.next_attempt_at and job.next_attempt_at > now:
            _continue_named_merge_job(job)
            return {'status': 'skipped_waiting'}
        if job.status not in (
            AnonymousMergeJob.STATUS_PENDING,
            AnonymousMergeJob.STATUS_RUNNING,
        ):
            return {'status': 'skipped'}
        token = uuid.uuid4()
        job.status = AnonymousMergeJob.STATUS_RUNNING
        job.claim_token = token
        job.claimed_until = now + MERGE_LEASE
        job.attempt_count += 1
        job.started_at = job.started_at or now
        job.next_attempt_at = None
        job.save(update_fields=[
            'status', 'claim_token', 'claimed_until', 'attempt_count',
            'started_at', 'next_attempt_at', 'updated_at',
        ])
    logger.info(
        'profile merge started merge_kind=anonymous job_id=%s worker=%s '
        'host=%s stage=%s attempt=%s',
        job.id, worker, socket.gethostname(), job.stage, job.attempt_count,
    )
    logger.info(
        'anonymous merge claimed job=%s worker=%s host=%s stage=%s attempt=%s',
        job.id, worker, socket.gethostname(), job.stage, job.attempt_count,
    )
    process_merge_job(job, token)
    job = _release_for_event_chain(job, token)
    _continue_named_merge_job(job)
    return {'status': 'ok', 'job_status': job.status, 'stage': job.stage}


def _continue_named_merge_job(job):
    from games.identity.merge.events import events_enabled, publish_anonymous_merge_event
    if not events_enabled():
        return
    if job.status in (
        AnonymousMergeJob.STATUS_COMPLETED,
        AnonymousMergeJob.STATUS_FAILED,
    ):
        return
    delay = 0
    if job.next_attempt_at and job.next_attempt_at > timezone.now():
        delay = int((job.next_attempt_at - timezone.now()).total_seconds())
    publish_anonymous_merge_event(job.pk, delay_seconds=delay)


def run_anonymous_merge_queue(*, limit=1, worker='cron'):
    processed = 0
    for _ in range(max(0, int(limit))):
        claimed = claim_next_merge_job(worker=worker)
        if claimed is None:
            break
        job, token = claimed
        process_merge_job(job, token)
        job = _release_for_event_chain(job, token)
        _continue_named_merge_job(job)
        processed += 1
    return processed
