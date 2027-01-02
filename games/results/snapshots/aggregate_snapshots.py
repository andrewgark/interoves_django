"""Durable monthly table publications; HTTP only requests work and reads versions."""

import hashlib
import json
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Case, F, Q, Value, When
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from games.daily.registry import daily_game_counts_attempts
from games.models import (
    DailyAggregateSnapshot,
    DailyAggregateSnapshotRow,
    DailyAggregateSnapshotVersion,
    DailyResultProjection,
    DailyResultProjectionRefreshOutbox,
    DailyResultProjectionState,
    Profile,
    ProfileTeamMembership,
    Task,
    TaskGroup,
)

logger = logging.getLogger('application')
LEASE_SECONDS = 120
RETRY_SECONDS = 30
# Old versions exist only so «Загрузить ещё» on an open page keeps appending
# rows of the version it started with. Tables republish every minute, so a
# day of them would be thousands of versions of a thousand rows each.
VERSION_RETENTION = timedelta(hours=1)
# Ranking a month costs the same however many rows it returns, so a build reads
# every row with one query and only writes in batches.
BUILD_READ_LIMIT = 1_000_000
BUILD_BATCH_SIZE = 250
# The minute tick publishes waiting tables, so a request that has waited this
# long means the worker is behind, not that the next tick has yet to come.
DELAYED_AFTER = timedelta(minutes=10)
MINUTE_BUILD_LIMIT = 10
MINUTE_BUILD_BUDGET_SECONDS = 20
# Above the publication rate (a few tables a minute), so a backlog drains.
STALE_VERSION_DELETE_LIMIT = 20


def _requested_at_if_idle():
    # Preserve queue position while additional changes are coalesced.
    return Case(
        When(requested_revision=F('completed_revision'), then=Value(timezone.now())),
        default=F('requested_at'),
    )


class SnapshotVersionExpired(ValueError):
    """A progressive request must never append rows from a different version."""


def _source_versions(group_ids, states):
    result = {}
    for group_id in group_ids:
        state = states.get(group_id)
        if state is None or not state.coverage_complete:
            result[str(group_id)] = None
            continue
        # Legacy complete rows have no separate publication token yet. Their
        # timestamp is only a change detector, never a claimed successful date.
        result[str(group_id)] = str(state.published_version or (
            'legacy:{}:{}'.format(state.adapter_version, state.completed_at.isoformat())
        ))
    return result


def _states(game, group_ids, *, lock=False):
    qs = DailyResultProjectionState.objects.filter(game=game, task_group_id__in=group_ids)
    if lock:
        qs = qs.select_for_update()
    return {row.task_group_id: row for row in qs}


def _serialize_columns(columns):
    return [{
        'link_id': col.link.pk, 'group_id': col.link.task_group_id,
        'number': str(col.link.number), 'label': str(col.label),
        'max_score': float(col.max_score) if col.max_score is not None else None,
        'url': col.url,
        'published_at': col.published_at.isoformat() if col.published_at else None,
        'task_ids': sorted(task.pk for task in col.link.task_group.result_tasks),
    } for col in columns]


def _signature(columns, states):
    payload = {
        'columns': _serialize_columns(columns),
        'sources': _source_versions([col.link.task_group_id for col in columns], states),
        'dirty': [(key, value.is_valid, value.full_refresh_required,
                   value.pending_actor_refreshes, value.adapter_version)
                  for key, value in sorted(states.items())],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


# Bumped when the stored row shape changes, so every month republishes once.
# 2: rows carry eligible_count / timed_count for average-based ranking.
# 3: eligible_count also skips releases played before publication.
# 4: authored releases receive their maximum score; ranking uses score sums.
ROW_FORMAT = 4

# Games written as one set by one author. Whoever wrote every release (and a
# team with that author) has nothing to play, so a row made only of author
# credit would claim a perfect month. Daily games keep such rows: early in a
# month the author of its only release still belongs in the table.
SOLE_AUTHOR_HIDDEN_GAMES = frozenset({'advent'})


def _policy_signature(group_ids):
    """Authorship affects eligibility even without new attempt publications."""
    authors = list(TaskGroup.authors.through.objects.filter(
        taskgroup_id__in=group_ids,
    ).order_by('taskgroup_id', 'profile_id').values_list('taskgroup_id', 'profile_id'))
    ids = {profile_id for _, profile_id in authors}
    memberships = list(ProfileTeamMembership.objects.filter(profile_id__in=ids).order_by(
        'profile_id', 'team_id',
    ).values_list('profile_id', 'team_id'))
    primary = list(Profile.objects.filter(pk__in=ids).order_by('pk').values_list('pk', 'team_on_id'))
    return hashlib.sha256(json.dumps([ROW_FORMAT, authors, memberships, primary]).encode()).hexdigest()


def _authored_groups(group_ids):
    """``(by user id, by team id)`` -> releases among ``group_ids`` they wrote.

    Mirrors the table's eligibility: a team wrote a release when an author
    is its member or has it as the primary team.
    """
    by_user, by_team = defaultdict(set), defaultdict(set)
    pairs = list(TaskGroup.authors.through.objects.filter(
        taskgroup_id__in=group_ids,
    ).values_list('taskgroup_id', 'profile_id'))
    for group_id, profile_id in pairs:
        by_user[profile_id].add(group_id)
    if by_user:
        teams = defaultdict(set)
        for profile_id, team_id in ProfileTeamMembership.objects.filter(
            profile_id__in=list(by_user),
        ).values_list('profile_id', 'team_id'):
            teams[profile_id].add(team_id)
        for profile_id, team_id in Profile.objects.filter(
            pk__in=list(by_user), team_on__isnull=False,
        ).values_list('pk', 'team_on_id'):
            teams[profile_id].add(team_id)
        for profile_id, groups in by_user.items():
            for team_id in teams[profile_id]:
                by_team[team_id] |= groups
    return by_user, by_team


def _prepublication_groups(game, group_ids):
    """``{(actor_type, actor_key): releases}`` played before publication.

    Testers' plays are not in the table, like an author's; their release
    must not count as a skipped one either.
    """
    out = defaultdict(set)
    for group_id, kind, key in DailyResultProjection.objects.filter(
        game=game, task_group_id__in=group_ids, is_prepublication=True,
    ).values_list('task_group_id', 'actor_type', 'actor_key'):
        out[(kind, key)].add(group_id)
    return out


def _eligible_count(row, release_count, authored, prepublication=None):
    """Releases of the month the actor could play: not written, not tested."""
    by_user, by_team = authored
    if row['actor_type'] == 'user':
        skipped = set(by_user.get(row['user_id'], ()))
    elif row['actor_type'] == 'team':
        skipped = set(by_team.get(row['team_id'], ()))
    else:
        skipped = set()
    if prepublication:
        skipped |= prepublication.get((row['actor_type'], str(row['actor_key'])), set())
    return max(0, release_count - len(skipped))


def _incomplete_attempt_groups(game, group_ids):
    if not daily_game_counts_attempts(game.pk):
        return set()
    return set(DailyResultProjection.objects.filter(
        game=game, task_group_id__in=group_ids, attempts_count=0,
    ).values_list('task_group_id', flat=True).distinct())


def _pending_outbox(game, group_ids):
    return DailyResultProjectionRefreshOutbox.objects.filter(
        game=game, task_group_id__in=group_ids,
        status__in=(DailyResultProjectionRefreshOutbox.STATUS_PENDING,
                    DailyResultProjectionRefreshOutbox.STATUS_SENDING),
    )


def request_monthly_snapshot(game, month, columns):
    """Coalesce durable work by month, independently of filters and pagination."""
    group_ids = [col.link.task_group_id for col in columns]
    states = _states(game, group_ids)
    policy_signature = _policy_signature(group_ids)
    signature = hashlib.sha256(json.dumps([
        _signature(columns, states), policy_signature,
        sorted(_incomplete_attempt_groups(game, group_ids)),
        sorted(_pending_outbox(game, group_ids).values_list('task_group_id', flat=True).distinct()),
    ]).encode()).hexdigest()
    snapshot, _ = DailyAggregateSnapshot.objects.get_or_create(game=game, month=month)
    # An older worker can acknowledge a request using its older row format.
    # Requeue that publication once the new worker is running, even when the
    # request signature itself has not changed.
    needs_repair = (
        snapshot.requested_signature == signature
        and snapshot.requested_revision <= snapshot.completed_revision
        and snapshot.published_version_id
        and not DailyAggregateSnapshotVersion.objects.filter(
            pk=snapshot.published_version_id, dependency_signature=policy_signature,
        ).exists()
    )
    if needs_repair:
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk).filter(
            requested_revision__lte=F('completed_revision')
        ).update(
            requested_signature=signature, requested_revision=F('requested_revision') + 1,
            requested_at=timezone.now(),
        )
    elif snapshot.requested_signature != signature:
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk).exclude(
            requested_signature=signature,
        ).update(
            requested_signature=signature, requested_revision=F('requested_revision') + 1,
            requested_at=_requested_at_if_idle(),
        )
    snapshot.refresh_from_db()
    return snapshot, states


def _version_columns(version):
    from games.results.standings.aggregate_leaderboard import ReleaseColumn

    task_ids = [pk for col in version.columns for pk in col.get('task_ids', [])]
    tasks = {task.pk: task for task in Task.objects.filter(pk__in=task_ids).only(
        'id', 'task_group_id', 'answer',
    )}
    columns = []
    missing = set(version.missing_releases)
    for data in version.columns:
        group = SimpleNamespace(result_tasks=[
            tasks[pk] for pk in data.get('task_ids', []) if pk in tasks
        ])
        link = SimpleNamespace(
            pk=data['link_id'], number=data['number'],
            task_group_id=data['group_id'], task_group=group,
        )
        col = ReleaseColumn(
            link=link, label=data['label'], url=data['url'],
            max_score=None if data['group_id'] in missing else data['max_score'],
            published_at=parse_datetime(data['published_at']) if data['published_at'] else None,
            pending=data['group_id'] in missing,
        )
        columns.append(col)
    return columns


def build_saved_monthly_page(request, game, columns, month_context):
    from games.results.standings.aggregate_leaderboard import _build_projection_aggregate_page

    month = month_context[1]
    if month is None:
        return _build_projection_aggregate_page(
            request, game, columns, aggregate_period='month',
            month_context=month_context, saved_monthly=True,
        )
    snapshot, states = request_monthly_snapshot(game, month, columns)
    pinned = request.GET.get('snapshot')
    version = None
    if pinned:
        try:
            version = snapshot.versions.filter(
                pk=uuid.UUID(pinned), published_at__isnull=False,
            ).first()
        except (ValueError, TypeError, AttributeError):
            pass
        if version is None and request.GET.get('partial') == '1':
            raise SnapshotVersionExpired()
    valid_pin = version is not None
    if version is None and snapshot.published_version_id:
        version = snapshot.versions.get(pk=snapshot.published_version_id)
    saved_columns = _version_columns(version) if version else [
        replace(col, max_score=None, pending=True) for col in columns
    ]
    data = _build_projection_aggregate_page(
        request, game, saved_columns, aggregate_period='month',
        month_context=month_context, saved_monthly=True, snapshot_version=version,
    )
    from games.daily.projection import projection_state_is_valid
    dirty = any(not projection_state_is_valid(states.get(col.link.task_group_id), game) for col in columns)
    dirty = dirty or bool(_incomplete_attempt_groups(game, [col.link.task_group_id for col in columns]))
    outbox = _pending_outbox(game, [col.link.task_group_id for col in columns])
    dirty = dirty or outbox.exists()
    pending = snapshot.requested_revision > snapshot.completed_revision
    delayed = bool(snapshot.last_error) or (
        pending and snapshot.requested_at < timezone.now() - DELAYED_AFTER
    ) or outbox.filter(created_at__lt=timezone.now() - DELAYED_AFTER).exists()
    data.update({
        'aggregate_snapshot_id': str(version.pk) if version else '',
        'aggregate_snapshot_view': getattr(request, '_aggregate_snapshot_view', ''),
        'aggregate_snapshot_updated_at': version.published_at if version else None,
        'aggregate_snapshot_preparing': version is None,
        'aggregate_snapshot_updating': bool(version and (pending or dirty)),
        'aggregate_snapshot_delayed': delayed,
        'aggregate_snapshot_missing': version.missing_releases if version else [
            col.link.task_group_id for col in columns
        ],
        'aggregate_snapshot_expired': bool(pinned and not valid_pin),
        'aggregate_snapshot_newer': bool(version and snapshot.published_version_id and version.pk != snapshot.published_version_id),
    })
    return data


def request_snapshots_for_release(game_id, group_id):
    """Worker publication invalidates existing boards, never the gameplay write."""
    # A schedule edit can move a release to another month. Touch all requested
    # months for this game; source signatures coalesce unchanged publications.
    DailyAggregateSnapshot.objects.filter(game_id=game_id).filter(
        Q(published_version__isnull=True)
        | Q(published_version__source_versions__has_key=str(group_id))
    ).update(
        requested_revision=F('requested_revision') + 1, requested_at=_requested_at_if_idle(),
    )


def _queue_release_repairs(game, group_ids, states, incomplete):
    from games.daily.projection import projection_state_is_valid, scorer_adapter_version
    from games.realtime.projection import publish_projection_refresh

    pending = []
    for group_id in group_ids:
        state = states.get(group_id)
        if projection_state_is_valid(state, game) and group_id not in incomplete:
            continue
        pending.append(group_id)
        full = (state is None or not state.coverage_complete or state.full_refresh_required
                or state.adapter_version != scorer_adapter_version(game, group_id) or group_id in incomplete)
        # Runs in the background worker, which keeps PROJECTION_REFRESH_EVENTS
        # off for its inline outbox; it still has the queue URL for repairs.
        if not publish_projection_refresh(
            game.pk, group_id, mode='full' if full else 'actor', ignore_events_flag=True,
        ):
            raise RuntimeError('release refresh queue is unavailable')
    return pending


def _claim(snapshot_id):
    now = timezone.now()
    with transaction.atomic():
        row = DailyAggregateSnapshot.objects.select_for_update().select_related('game').get(pk=snapshot_id)
        if row.completed_revision >= row.requested_revision:
            return None
        if (row.lease_until and row.lease_until > now) or (row.next_attempt_at and row.next_attempt_at > now):
            return None
        row.lease_token = uuid.uuid4()
        row.lease_until = now + timedelta(seconds=LEASE_SECONDS)
        row.attempts += 1
        row.save(update_fields=['lease_token', 'lease_until', 'attempts'])
        return row


def _publish(snapshot):
    from games.results.standings.aggregate_leaderboard import (
        _monthly_columns,
        _projection_page_cells,
        _projection_rank_page,
    )

    game = snapshot.game
    columns, selected, *_ = _monthly_columns(game, snapshot.month.strftime('%Y-%m'))
    if selected != snapshot.month:
        # A removed month must not accidentally publish a different month under
        # its key. Leave an existing version visible until schedule reconciliation.
        columns = []
    group_ids = [col.link.task_group_id for col in columns]
    states = _states(game, group_ids)
    sources = _source_versions(group_ids, states)
    incomplete = _incomplete_attempt_groups(game, group_ids)
    usable = [group_id for group_id in group_ids if sources[str(group_id)] is not None and group_id not in incomplete]
    serialized_columns = _serialize_columns(columns)
    current = DailyAggregateSnapshotVersion.objects.filter(pk=snapshot.published_version_id).first()
    prior_columns = {col['group_id']: col for col in current.columns} if current else {}
    from games.daily.projection import scorer_adapter_version
    for index, col in enumerate(serialized_columns):
        group_id = col['group_id']
        state = states.get(group_id)
        if group_id not in usable or state is None:
            continue
        if state.full_refresh_required or state.adapter_version != scorer_adapter_version(game, group_id):
            # Keep the maximum and task metadata that belong to the old scores
            # while a structural/scoring change is being rebuilt.
            if (current and group_id in prior_columns
                    and group_id not in current.missing_releases
                    and current.source_versions.get(str(group_id)) == sources[str(group_id)]):
                serialized_columns[index] = prior_columns[group_id]
            else:
                usable.remove(group_id)
    missing = [group_id for group_id in group_ids if group_id not in usable]
    policy_signature = _policy_signature(group_ids)
    repair_error = ''
    try:
        pending = _queue_release_repairs(game, group_ids, states, incomplete)
    except RuntimeError as exc:
        pending = group_ids
        repair_error = str(exc)
        logger.warning('aggregate_snapshot_repair_queue_failed game=%s month=%s', game.pk, snapshot.month)

    if group_ids and not usable:
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk, lease_token=snapshot.lease_token).update(
            lease_token=None, lease_until=None, requested_at=timezone.now(),
            next_attempt_at=timezone.now() + timedelta(seconds=RETRY_SECONDS),
            last_error=repair_error,
        )
        return 'waiting_for_releases'

    unchanged = bool(current and current.columns == serialized_columns
                     and current.source_versions == sources
                     and current.dependency_signature == policy_signature
                     and current.missing_releases == missing)
    if unchanged:
        _finish_publication(snapshot, current, group_ids, sources, policy_signature, pending, repair_error)
        return 'unchanged'

    version = DailyAggregateSnapshotVersion.objects.create(
        snapshot=snapshot, columns=serialized_columns, dependency_signature=policy_signature,
        source_versions=sources, missing_releases=missing,
    )
    authored = _authored_groups(usable)
    prepublication = _prepublication_groups(game, usable)
    maximum_by_group = {
        col['group_id']: col['max_score']
        for col in serialized_columns
        if col['group_id'] in usable and col['max_score'] is not None
    }

    def author_credit(row):
        groups = (authored[0].get(row['user_id'], ()) if row['actor_type'] == 'user'
                  else authored[1].get(row['team_id'], ()) if row['actor_type'] == 'team'
                  else ())
        return {group_id: maximum_by_group[group_id] for group_id in groups if group_id in maximum_by_group}

    try:
        ranked, total, _ = _projection_rank_page(
            game, usable, 1, snapshot_build=True, page_size=BUILD_READ_LIMIT,
        )
        if len(ranked) < total:
            raise RuntimeError('snapshot has more rows than one build reads')
        for start in range(0, len(ranked), BUILD_BATCH_SIZE):
            renewed = DailyAggregateSnapshot.objects.filter(
                pk=snapshot.pk, lease_token=snapshot.lease_token,
            ).update(lease_until=timezone.now() + timedelta(seconds=LEASE_SECONDS))
            if not renewed:
                raise RuntimeError('snapshot refresh lease was replaced')
            values = ranked[start:start + BUILD_BATCH_SIZE]
            cells = _projection_page_cells(game, usable, values, include_hidden=True)
            snapshot_rows = []
            for row in values:
                identity = (row['actor_type'], row['actor_key'])
                credited = author_credit(row)
                row_cells = {str(key): float(value) for key, value in cells[identity].items()}
                row_cells.update({str(key): value for key, value in credited.items()})
                snapshot_rows.append(
                    DailyAggregateSnapshotRow(
                        version=version, actor_type=row['actor_type'], actor_key=row['actor_key'],
                        team_id=row['team_id'], user_id=row['user_id'], anon_key=row['anon_key'],
                        score=Decimal(str(row['window_score'])) + sum(
                            (Decimal(str(value)) for value in credited.values()), Decimal('0')
                        ), attempts_count=row['attempts_count'],
                        played_count=row['played_count'], total_time_ms=row['total_time_ms'],
                        used_fallback_time=bool(row.get('used_fallback_time')),
                        eligible_count=_eligible_count(row, len(usable), authored, prepublication),
                        timed_count=int(row.get('timed_count') or 0),
                        cells=row_cells,
                    )
                )
            DailyAggregateSnapshotRow.objects.bulk_create(snapshot_rows, batch_size=50)
        # An author who did not play another release still belongs in the month.
        existing_users = set(version.rows.filter(actor_type='user').values_list('user_id', flat=True))
        existing_teams = set(version.rows.filter(actor_type='team').values_list('team_id', flat=True))
        author_only = []

        def wrote_everything(groups):
            return game.pk in SOLE_AUTHOR_HIDDEN_GAMES and set(usable) <= set(groups)

        for user_id, groups in authored[0].items():
            credited = {group_id: maximum_by_group[group_id] for group_id in groups if group_id in maximum_by_group}
            if user_id not in existing_users and credited and not wrote_everything(groups):
                author_only.append(DailyAggregateSnapshotRow(
                    version=version, actor_type='user', actor_key=str(user_id), user_id=user_id,
                    score=sum((Decimal(str(value)) for value in credited.values()), Decimal('0')),
                    cells={str(key): value for key, value in credited.items()},
                ))
        for team_id, groups in authored[1].items():
            credited = {group_id: maximum_by_group[group_id] for group_id in groups if group_id in maximum_by_group}
            if team_id not in existing_teams and credited and not wrote_everything(groups):
                author_only.append(DailyAggregateSnapshotRow(
                    version=version, actor_type='team', actor_key=str(team_id), team_id=team_id,
                    score=sum((Decimal(str(value)) for value in credited.values()), Decimal('0')),
                    cells={str(key): value for key, value in credited.items()},
                ))
        DailyAggregateSnapshotRow.objects.bulk_create(author_only, batch_size=50)
        _finish_publication(snapshot, version, group_ids, sources, policy_signature, pending, repair_error)
        logger.info('aggregate_snapshot_published game=%s month=%s version=%s missing=%s',
                    game.pk, snapshot.month, version.pk, len(missing))
        return 'published'
    except Exception:
        version.delete()
        raise


def _finish_publication(snapshot, version, group_ids, sources, policy_signature, pending, error):
    with transaction.atomic():
        locked = DailyAggregateSnapshot.objects.select_for_update().get(pk=snapshot.pk)
        if locked.lease_token != snapshot.lease_token:
            raise RuntimeError('snapshot refresh lease was replaced')
        current_sources = _source_versions(group_ids, _states(snapshot.game, group_ids, lock=True))
        if current_sources != sources or _policy_signature(group_ids) != policy_signature:
            raise RuntimeError('snapshot source versions changed during build')
        now = timezone.now()
        if version.published_at is None:
            version.published_at = now
            version.save(update_fields=['published_at'])
        locked.published_version = version
        locked.completed_revision = snapshot.requested_revision
        locked.requested_revision = max(locked.requested_revision, snapshot.requested_revision + bool(pending))
        locked.lease_token = None
        locked.lease_until = None
        locked.attempts = 0
        locked.last_error = error
        locked.checked_at = now
        locked.requested_at = now
        locked.next_attempt_at = now + timedelta(seconds=RETRY_SECONDS) if pending else None
        locked.save(update_fields=[
            'published_version', 'completed_revision', 'requested_revision', 'lease_token',
            'lease_until', 'attempts', 'last_error', 'checked_at', 'next_attempt_at', 'requested_at',
        ])


def refresh_monthly_snapshot(snapshot_id):
    snapshot = _claim(snapshot_id)
    if snapshot is None:
        return 'skipped'
    try:
        return _publish(snapshot)
    except Exception as exc:
        delay = min(300, 2 ** min(snapshot.attempts, 8))
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk, lease_token=snapshot.lease_token).update(
            lease_token=None, lease_until=None, next_attempt_at=timezone.now() + timedelta(seconds=delay),
            requested_at=timezone.now(),
            last_error='{}: {}'.format(type(exc).__name__, exc)[:2000],
        )
        logger.exception('aggregate_snapshot_failed game=%s month=%s', snapshot.game_id, snapshot.month)
        return 'failed'


def _due_snapshots(now):
    return DailyAggregateSnapshot.objects.filter(
        requested_revision__gt=F('completed_revision'),
    ).filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lte=now),
    )


def build_due_monthly_snapshots(*, limit=MINUTE_BUILD_LIMIT, budget_seconds=MINUTE_BUILD_BUDGET_SECONDS):
    """Minute tick: publish tables that wait for a rebuild, the current month first.

    A build takes about a second, so new results reach the table within a
    minute or two. Signature checks and version cleanup stay on the
    reconcile tick; leases keep the two ticks from building one month twice.
    """
    now = timezone.now()
    current_month = timezone.localdate().replace(day=1)
    due = list(_due_snapshots(now).annotate(
        is_past=Case(When(month__gte=current_month, then=Value(0)), default=Value(1)),
    ).order_by('is_past', 'requested_at').values_list('pk', flat=True)[:limit])
    started = time.monotonic()
    result = []
    for pk in due:
        if time.monotonic() - started > budget_seconds:
            break
        result.append(refresh_monthly_snapshot(pk))
    delete_stale_snapshot_versions()
    return result


def delete_stale_snapshot_versions(*, limit=STALE_VERSION_DELETE_LIMIT):
    """Drop versions past retention. Never the active one; also candidates
    abandoned by killed workers."""
    now = timezone.now()
    active = DailyAggregateSnapshot.objects.exclude(published_version=None).values('published_version_id')
    stale = DailyAggregateSnapshotVersion.objects.filter(
        Q(published_at__lt=now - VERSION_RETENTION)
        | Q(published_at__isnull=True, created_at__lt=now - timedelta(seconds=LEASE_SECONDS * 2)),
    ).exclude(pk__in=active).order_by('created_at').values_list('pk', flat=True)[:limit]
    DailyAggregateSnapshotVersion.objects.filter(pk__in=list(stale)).delete()


def reconcile_monthly_snapshots(*, limit=2):
    """Called by the existing background reconcile queue; never by HTTP."""
    now = timezone.now()
    # Revisit a bounded set even without notifications (worker crash, author /
    # visibility edits, timing-only changes). This also renews source signatures.
    check_rows = list(DailyAggregateSnapshot.objects.filter(
        checked_at__lt=now - timedelta(minutes=5),
    ).select_related('game').order_by('checked_at')[:limit])
    from games.results.standings.aggregate_leaderboard import _monthly_columns
    for row in check_rows:
        columns, selected, *_ = _monthly_columns(row.game, row.month.strftime('%Y-%m'))
        request_monthly_snapshot(row.game, row.month, columns if selected == row.month else [])
        DailyAggregateSnapshot.objects.filter(pk=row.pk).update(checked_at=now)
    due = _due_snapshots(now).order_by('requested_at').values_list('pk', flat=True)[:limit]
    result = [refresh_monthly_snapshot(pk) for pk in list(due)]
    delete_stale_snapshot_versions()
    return result
