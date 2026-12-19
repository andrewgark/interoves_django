from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from games.models import DailyAggregateSnapshot, DailyAggregateSnapshotVersion, Game, HTMLPage, Project
from games.results.snapshots import aggregate_snapshots


class MinuteSnapshotBuildTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='sections', defaults={})
        for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
        cls.game = Game.objects.create(
            id='minute_snapshot_test', name='Minute snapshot', author='test',
            author_extra='', project_id='sections', is_ready=True,
        )

    def _snapshot(self, month, *, waited_minutes, **fields):
        snapshot = DailyAggregateSnapshot.objects.create(game=self.game, month=month)
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk).update(
            requested_revision=2, completed_revision=1,
            requested_at=timezone.now() - timedelta(minutes=waited_minutes), **fields,
        )
        return snapshot.pk

    def test_current_month_is_built_before_older_waiting_months(self):
        current = timezone.localdate().replace(day=1)
        previous = (current - timedelta(days=1)).replace(day=1)
        old = self._snapshot(previous, waited_minutes=30)
        fresh = self._snapshot(current, waited_minutes=1)
        idle = DailyAggregateSnapshot.objects.create(
            game=self.game, month=date(2020, 1, 1), requested_revision=1, completed_revision=1,
        ).pk
        leased = self._snapshot(date(2020, 2, 1), waited_minutes=60,
                                lease_until=timezone.now() + timedelta(minutes=1))
        backoff = self._snapshot(date(2020, 3, 1), waited_minutes=60,
                                 next_attempt_at=timezone.now() + timedelta(minutes=1))

        with patch.object(aggregate_snapshots, 'refresh_monthly_snapshot',
                          side_effect=lambda pk: pk) as refresh:
            built = aggregate_snapshots.build_due_monthly_snapshots()

        self.assertEqual(built, [fresh, old])
        self.assertEqual(refresh.call_count, 2)
        self.assertNotIn(idle, built)
        self.assertNotIn(leased, built)
        self.assertNotIn(backoff, built)

    def test_time_budget_stops_after_the_running_build(self):
        current = timezone.localdate().replace(day=1)
        self._snapshot(current, waited_minutes=2)
        self._snapshot((current - timedelta(days=1)).replace(day=1), waited_minutes=1)

        with patch.object(aggregate_snapshots, 'refresh_monthly_snapshot', side_effect=lambda pk: pk), \
                patch.object(aggregate_snapshots.time, 'monotonic', side_effect=[0, 0, 100]):
            built = aggregate_snapshots.build_due_monthly_snapshots(budget_seconds=20)

        self.assertEqual(len(built), 1)

    def test_minute_tick_drops_versions_past_retention_but_keeps_the_active_one(self):
        snapshot = DailyAggregateSnapshot.objects.create(
            game=self.game, month=date(2020, 1, 1), requested_revision=1, completed_revision=1,
        )
        old = timezone.now() - aggregate_snapshots.VERSION_RETENTION - timedelta(minutes=1)

        def version(published_at):
            return DailyAggregateSnapshotVersion.objects.create(
                snapshot=snapshot, columns=[], source_versions={}, published_at=published_at,
            )

        active, stale, recent = version(old), version(old), version(timezone.now())
        DailyAggregateSnapshot.objects.filter(pk=snapshot.pk).update(published_version=active)

        aggregate_snapshots.build_due_monthly_snapshots()

        self.assertEqual(
            set(DailyAggregateSnapshotVersion.objects.filter(snapshot=snapshot).values_list('pk', flat=True)),
            {active.pk, recent.pk},
        )
        self.assertFalse(DailyAggregateSnapshotVersion.objects.filter(pk=stale.pk).exists())
