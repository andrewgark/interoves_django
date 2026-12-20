import json
import os
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.core.management import call_command
from django.db import connection, transaction
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from games.daily.completion.scoring import Actor, _bulk_actor_task_result_points_sql, bulk_actor_task_progress
from games.daily.projection import (
    _canonical_group_results,
    compare_task_result_projection,
    load_task_result_projection_rows,
    refresh_daily_result_projection,
    schedule_actor_projection,
    schedule_full_projection_refresh,
)
from games.identity.merge.anon_steps import claim_and_migrate_anon_history
from games.models import (
    AnonAccountClaim,
    Attempt,
    ChainTaskState,
    CheckerType,
    DailyResultProjection,
    DailyResultProjectionDirtyActor,
    DailyResultProjectionRefreshOutbox,
    DailyResultProjectionState,
    DailyTaskResultProjection,
    Game,
    GameTaskGroup,
    HiddenAnonKey,
    Hint,
    HintAttempt,
    HTMLPage,
    Profile,
    Project,
    ReplaySlot,
    Task,
    TaskGroup,
    Team,
)
from games.puzzles.salad.rules import dump_state, score_for_state


class DailyResultProjectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='sections')
        CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')
        for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})

    def setUp(self):
        self.game = Game.objects.create(
            id='projection_test', name='Projection test', author='test', author_extra='',
            project_id='sections', is_ready=True,
        )
        self.group = TaskGroup.objects.create(label='projection group')
        GameTaskGroup.objects.create(game=self.game, task_group=self.group, number='1', name='Release 1')

    def test_schedule_change_invalidates_prepublication_projection(self):
        from games.daily.page.section import SCHEDULES

        state = DailyResultProjectionState.objects.create(
            game=self.game,
            task_group=self.group,
            source_revision=5,
            coverage_complete=True,
            is_valid=True,
            full_refresh_required=False,
        )
        self.game.tags = {'projection_test_publish_start': '2026-01-01T00:00:00+03:00'}
        with patch.dict(
            SCHEDULES,
            {'projection_test': SimpleNamespace(publish_start_tag='projection_test_publish_start')},
        ):
            self.game.save(update_fields=['tags'])

        state.refresh_from_db()
        self.assertEqual(state.source_revision, 6)
        self.assertFalse(state.is_valid)
        self.assertTrue(state.full_refresh_required)

    def test_salad_projection_uses_canonical_state_calculator(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='word_salad', points=1,
            checker_data=json.dumps({'grid': list('abcdefghijklmnop'), 'words': ['abc']}), text='Salad',
        )
        state = dump_state({'solved_indices': [0, 1, 1, 20], 'hint_counts': {'0': 1, '3': 2}})
        attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key='salad-projection-actor',
            text='solve', status='Partial', points=0, state=state,
        )
        expected = score_for_state(attempt.state)
        results = _canonical_group_results(self.game, self.group)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[('anon', 'salad-projection-actor')]['score'], expected)
        refresh_daily_result_projection(self.game, self.group, results=results)
        projection = DailyResultProjection.objects.get(game=self.game, task_group=self.group)
        self.assertEqual(projection.score, expected)
        state = DailyResultProjectionState.objects.get(game=self.game, task_group=self.group)
        self.assertTrue(state.coverage_complete)
        self.assertTrue(state.is_valid)
        self.assertFalse(state.full_refresh_required)

    def test_task_ui_only_save_does_not_invalidate_projection(self):
        task = Task.objects.create(
            task_group=self.group, number='1', points=10,
            checker_data='answer', text='Question',
        )
        with patch('games.daily.projection.mark_projection_dirty') as mark_dirty:
            task.tags = {'featured': True}
            task.save(update_fields=['tags'])
        mark_dirty.assert_not_called()

    def test_task_semantic_save_invalidates_projection(self):
        task = Task.objects.create(
            task_group=self.group, number='1', points=10,
            checker_data='answer', text='Question',
        )
        with patch('games.daily.projection.mark_projection_dirty') as mark_dirty:
            with self.captureOnCommitCallbacks(execute=True):
                task.points = 11
                task.save(update_fields=['points'])
        mark_dirty.assert_called_once_with(
            self.game, self.group, full=True,
        )

    def test_deleted_source_invalidates_projection_after_commit(self):
        task = Task.objects.create(
            task_group=self.group, number='1', points=10,
            checker_data='answer', text='Question',
        )
        attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key='delete-after-commit',
            text='answer', status='Ok', points=10,
        )
        with patch('games.daily.projection.mark_projection_dirty') as mark_dirty:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    attempt.delete()
                    mark_dirty.assert_not_called()
            mark_dirty.assert_called_once_with(self.game, self.group, full=True)

        hint = Hint.objects.create(task=task, number='1', points_penalty=Decimal('2'))
        hint_attempt = HintAttempt.objects.create(
            hint=hint, anon_key='delete-hint-after-commit', is_real_request=True,
        )
        with patch('games.daily.projection.mark_projection_dirty') as mark_dirty:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    hint_attempt.delete()
                    mark_dirty.assert_not_called()
            mark_dirty.assert_called_once_with(self.game, self.group, full=True)

    def test_ordinary_projection_uses_best_attempt_and_hint_penalty(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        first_time = timezone.now() - timedelta(seconds=12)
        first_attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key='hinted', text='a', status='Wrong', points=2,
        )
        first_attempt.time = first_time
        first_attempt.save(update_fields=['time'])
        second_attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key='hinted', text='answer', status='Ok', points=9,
        )
        second_attempt.time = first_time + timedelta(seconds=7)
        second_attempt.save(update_fields=['time'])
        hint = Hint.objects.create(task=task, number='1', desc='hint', points_penalty=Decimal('2'))
        HintAttempt.objects.create(hint=hint, anon_key='hinted', is_real_request=True)
        result = _canonical_group_results(self.game, self.group)
        self.assertEqual(result[('anon', 'hinted')]['score'], Decimal('7'))
        self.assertEqual(result[('anon', 'hinted')]['attempts_count'], 2)
        refresh_daily_result_projection(self.game, self.group, results=result)
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('7'))
        cell = DailyTaskResultProjection.objects.get()
        self.assertEqual(cell.result_points, Decimal('7'))
        self.assertEqual(cell.best_status, 'Ok')
        self.assertEqual(cell.attempts_count, 2)
        self.assertEqual(cell.hint_numbers, ['1'])
        self.assertEqual(
            DailyResultProjection.objects.get().fallback_duration_seconds,
            7,
        )
        projected_rows = load_task_result_projection_rows(
            self.game, self.group, [task.pk], actor_types={'anon'},
        )
        actor, info = projected_rows[task.pk][0]
        self.assertEqual(actor.anon_key, 'hinted')
        self.assertEqual(info.get_result_points(), 7)
        self.assertEqual(info.get_n_attempts(), 2)
        self.assertEqual(info.get_hint_numbers(), ['1'])
        self.assertEqual(
            compare_task_result_projection(
                self.game, self.group, [task.pk], actor_types={'anon'},
            ),
            [],
        )

    def test_task_projection_mismatch_falls_back_to_canonical_path(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='mismatch-actor',
            text='answer', status='Ok', points=9,
        )
        refresh_daily_result_projection(self.game, self.group)
        DailyTaskResultProjection.objects.filter(
            game=self.game, task_group=self.group, task=task,
        ).update(result_points=8)
        with patch(
            'games.daily.projection.materialize._task_projection_compare_enabled',
            return_value=True,
        ):
            self.assertIsNone(load_task_result_projection_rows(
                self.game, self.group, [task.pk], actor_types={'anon'},
            ))

    def test_progress_reads_valid_task_projection_for_actor(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='progress-projection-actor',
            text='answer', status='Ok', points=10,
        )
        refresh_daily_result_projection(self.game, self.group)

        with patch('games.daily.completion.scoring._bulk_actor_task_result_points_sql') as canonical:
            solved, points = bulk_actor_task_progress(
                tasks=[task], actor=Actor(anon_key='progress-projection-actor'),
                game=self.game, include_other_games=True,
            )

        self.assertEqual(solved, {task.pk})
        self.assertEqual(points[task.pk], (10.0, True, 'Ok'))
        canonical.assert_not_called()

    def test_progress_falls_back_when_any_projection_state_is_invalid(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='progress-fallback-actor',
            text='answer', status='Ok', points=10,
        )
        refresh_daily_result_projection(self.game, self.group)
        DailyResultProjectionState.objects.filter(
            game=self.game, task_group=self.group,
        ).update(is_valid=False)

        with patch(
            'games.daily.completion.scoring._bulk_actor_task_result_points_sql',
            wraps=_bulk_actor_task_result_points_sql,
        ) as canonical:
            solved, points = bulk_actor_task_progress(
                tasks=[task], actor=Actor(anon_key='progress-fallback-actor'),
                game=self.game, include_other_games=True,
            )

        self.assertEqual(solved, {task.pk})
        self.assertEqual(points[task.pk], (10.0, True, 'Ok'))
        canonical.assert_called_once()

    def test_sampled_progress_mismatch_returns_canonical_value(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='progress-mismatch-actor',
            text='answer', status='Ok', points=10,
        )
        refresh_daily_result_projection(self.game, self.group)
        DailyTaskResultProjection.objects.filter(
            game=self.game, task_group=self.group, task=task,
        ).update(result_points=8)

        with patch('games.daily.projection.materialize._task_projection_compare_enabled', return_value=True):
            with self.assertLogs('application', level='WARNING') as captured:
                solved, points = bulk_actor_task_progress(
                    tasks=[task], actor=Actor(anon_key='progress-mismatch-actor'),
                    game=self.game, include_other_games=True,
                )

        self.assertEqual(solved, {task.pk})
        self.assertEqual(points[task.pk], (10.0, True, 'Ok'))
        self.assertIn('daily_actor_task_projection_mismatch', captured.output[0])

    def test_scoped_results_use_task_projection_without_attempt_query(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='read-path-actor',
            text='answer', status='Ok', points=10,
        )
        refresh_daily_result_projection(self.game, self.group)
        from games.site.pages.results.compute import _new_results_compute_uncached
        with patch(
            'games.daily.projection.materialize._task_projection_compare_enabled',
            return_value=False,
        ):
            with CaptureQueriesContext(connection) as queries:
                data = _new_results_compute_uncached(
                    self.game, 'general', task_group_number='1',
                )
        self.assertEqual(len(data['teams_sorted']), 1)
        self.assertFalse(any('games_attempt' in q['sql'].lower() for q in queries))

    def test_alphabetty_projection_uses_canonical_chain_hint_penalty(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='alphabetty', points=10,
            checker_data='secret', text='Alphabetty',
        )
        Attempt.manager.create(task=task, game=self.game, anon_key='alphabetty-actor', text='secret', status='Ok', points=10)
        ChainTaskState.objects.create(
            task=task, game=self.game, game_mode='general', anon_key='alphabetty-actor',
            state=json.dumps({'hints_taken': 2}),
        )
        results = _canonical_group_results(self.game, self.group)
        self.assertEqual(results[('anon', 'alphabetty-actor')]['score'], Decimal('8'))

    def test_replay_is_ignored_and_refresh_is_idempotent(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='replay-actor', text='answer',
            status='Ok', points=7,
        )
        slot = ReplaySlot.objects.create(
            game=self.game, task_group=self.group, anon_key='replay-actor', actor_key='a:replay-actor',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='replay-actor', replay_slot=slot,
            text='replay', status='Ok', points=99,
        )
        first = _canonical_group_results(self.game, self.group)
        self.assertEqual(first[('anon', 'replay-actor')]['score'], Decimal('7'))
        refresh_daily_result_projection(self.game, self.group, results=first)
        refresh_daily_result_projection(self.game, self.group)
        self.assertEqual(DailyResultProjection.objects.filter(game=self.game, task_group=self.group).count(), 1)
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('7'))

    def test_partial_refresh_failure_never_publishes_valid_state(self):
        with patch(
            'games.daily.projection.materialize._canonical_group_results',
            side_effect=RuntimeError('canonical failure'),
        ):
            with self.assertRaises(RuntimeError):
                refresh_daily_result_projection(self.game, self.group)
        state = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        )
        self.assertFalse(state.is_valid)
        self.assertFalse(state.coverage_complete)
        self.assertTrue(state.full_refresh_required)

    def test_attempt_and_hint_mutations_refresh_existing_actor(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key='mutable-actor',
            text='answer', status='Ok', points=4,
        )
        hint = Hint.objects.create(task=task, number='1', points_penalty=Decimal('2'))
        refresh_daily_result_projection(self.game, self.group)
        with self.captureOnCommitCallbacks(execute=True):
            attempt.points = 8
            attempt.save(update_fields=['points'])
        from games.daily.projection.outbox import dispatch_actor_projection_outbox
        dispatch_actor_projection_outbox(limit=20)
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('8'))
        with self.captureOnCommitCallbacks(execute=True):
            HintAttempt.objects.create(
                hint=hint, anon_key='mutable-actor', is_real_request=True,
            )
        dispatch_actor_projection_outbox(limit=20)
        state = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        )
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('6'))
        self.assertEqual(DailyTaskResultProjection.objects.get().result_points, Decimal('6'))
        self.assertEqual(DailyTaskResultProjection.objects.get().hint_numbers, ['1'])
        self.assertTrue(state.is_valid)
        self.assertFalse(state.full_refresh_required)

    def test_reconciliation_repairs_missing_release_and_is_read_only_by_default(self):
        output = StringIO()
        call_command(
            'reconcile_daily_result_projections', game=self.game.pk,
            limit=1, stdout=output,
        )
        self.assertIn('missing=1', output.getvalue())
        self.assertFalse(DailyResultProjectionState.objects.exists())
        call_command(
            'reconcile_daily_result_projections', game=self.game.pk,
            limit=1, apply=True, stdout=StringIO(),
        )
        state = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        )
        self.assertTrue(state.is_valid)
        self.assertTrue(state.coverage_complete)

    def test_actor_projection_hook_runs_after_commit_and_is_discarded_on_rollback(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                Attempt.manager.create(
                    task=task, game=self.game, anon_key='committed-hook',
                    text='answer', status='Ok', points=7,
                )
                schedule_actor_projection(
                    self.game, self.group, anon_key='committed-hook',
                )
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('7'))

        DailyResultProjection.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    Attempt.manager.create(
                        task=task, game=self.game, anon_key='rolled-back-hook',
                        text='answer', status='Ok', points=9,
                    )
                    schedule_actor_projection(
                        self.game, self.group, anon_key='rolled-back-hook',
                    )
                    raise RuntimeError('rollback source write')
            except RuntimeError:
                pass
        self.assertFalse(DailyResultProjection.objects.exists())

    def test_attempt_projection_wakeup_is_transactional_without_locking_projection_state(self):
        from games.models import DailyResultProjectionState

        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        state = DailyResultProjectionState.objects.create(
            game=self.game, task_group=self.group, source_revision=4,
            coverage_complete=True, is_valid=True, full_refresh_required=False,
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='outbox-actor',
            text='answer', status='Ok', points=7,
        )
        outbox = DailyResultProjectionRefreshOutbox.objects.get(
            game=self.game, task_group=self.group,
        )
        self.assertEqual((outbox.actor_type, outbox.actor_key), ('anon', 'outbox-actor'))
        state.refresh_from_db()
        self.assertEqual(state.source_revision, 4)
        self.assertTrue(state.is_valid)

        with self.assertRaisesRegex(RuntimeError, 'rollback source write'):
            with transaction.atomic():
                Attempt.manager.create(
                    task=task, game=self.game, anon_key='rolled-back-outbox',
                    text='another answer', status='Wrong', points=0,
                )
                raise RuntimeError('rollback source write')
        self.assertFalse(DailyResultProjectionRefreshOutbox.objects.filter(
            actor_key='rolled-back-outbox',
        ).exists())

    @patch.dict(os.environ, {'PROJECTION_REFRESH_EVENTS': '1'})
    @patch('games.realtime.projection.publish_projection_refresh', side_effect=[False, True])
    def test_projection_outbox_retries_publish_without_advancing_revision_twice(self, publish):
        from games.daily.projection.outbox import dispatch_actor_projection_outbox

        state = DailyResultProjectionState.objects.create(
            game=self.game, task_group=self.group, source_revision=3,
            coverage_complete=True, is_valid=True, full_refresh_required=False,
        )
        outbox = DailyResultProjectionRefreshOutbox.objects.create(
            game=self.game, task_group=self.group,
            actor_type='anon', actor_key='retry-outbox-actor',
        )

        first = dispatch_actor_projection_outbox(limit=1)
        self.assertEqual(first, {'claimed': 1, 'sent': 0, 'failed': 1})
        outbox.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual(outbox.status, DailyResultProjectionRefreshOutbox.STATUS_PENDING)
        self.assertEqual(outbox.prepared_revision, 4)
        self.assertEqual(state.source_revision, 4)
        self.assertFalse(state.is_valid)

        DailyResultProjectionRefreshOutbox.objects.filter(pk=outbox.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1),
        )
        second = dispatch_actor_projection_outbox(limit=1)
        self.assertEqual(second, {'claimed': 1, 'sent': 1, 'failed': 0})
        outbox.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual(outbox.status, DailyResultProjectionRefreshOutbox.STATUS_SENT)
        self.assertEqual(state.source_revision, 4)
        self.assertEqual(publish.call_count, 2)

    def test_lagging_outbox_makes_results_fall_back_to_attempts(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        refresh_daily_result_projection(self.game, self.group)
        # A solve whose outbox row the worker has not reached yet: the state
        # still says valid, but its cells are missing from the projection.
        Attempt.manager.create(
            task=task, game=self.game, anon_key='queued-solver',
            text='answer', status='Ok', points=10,
        )
        queued = DailyResultProjectionRefreshOutbox.objects.filter(
            game=self.game, task_group=self.group, actor_key='queued-solver',
        )
        self.assertTrue(queued.exists())
        self.assertTrue(DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        ).is_valid)
        self.assertEqual(
            load_task_result_projection_rows(self.game, self.group, [task.pk]), {},
        )
        queued.update(created_at=timezone.now() - timedelta(minutes=5))
        self.assertIsNone(
            load_task_result_projection_rows(self.game, self.group, [task.pk]),
        )
        actor = Actor(team_id=None, user_id=None, anon_key='queued-solver')
        from games.daily.projection import load_actor_task_result_points
        self.assertIsNone(load_actor_task_result_points(self.game, [task], actor))
        other = Actor(team_id=None, user_id=None, anon_key='someone-else')
        self.assertIsNotNone(load_actor_task_result_points(self.game, [task], other))

    def test_projection_outbox_refreshes_each_release_once_per_batch(self):
        from games.daily.projection.outbox import dispatch_actor_projection_outbox

        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        refresh_daily_result_projection(self.game, self.group)
        for index in range(3):
            Attempt.manager.create(
                task=task, game=self.game, anon_key='burst-{}'.format(index % 2),
                text='answer' if index else 'wrong', status='Ok' if index else 'Wrong',
                points=10 if index else 0,
            )
        pending = DailyResultProjectionRefreshOutbox.objects.filter(
            game=self.game, task_group=self.group, status='pending',
        ).count()
        self.assertGreaterEqual(pending, 3)
        with patch(
            'games.daily.projection._refresh_dirty_actors',
            wraps=__import__('games.daily.projection', fromlist=['x'])._refresh_dirty_actors,
        ) as refresh:
            result = dispatch_actor_projection_outbox(limit=20)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(result, {'claimed': pending, 'sent': pending, 'failed': 0})
        self.assertEqual(
            sorted(DailyTaskResultProjection.objects.values_list('actor_key', flat=True)),
            ['burst-0', 'burst-1'],
        )
        self.assertTrue(DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        ).is_valid)

    def test_worker_drains_full_outbox_batches_within_budget(self):
        from games.management.commands.run_worker import _drain_projection_outbox

        claims = iter([50, 50, 7, 50])
        calls = []

        def dispatch(*, limit):
            calls.append(limit)
            claimed = next(claims)
            return {'claimed': claimed, 'sent': claimed, 'failed': 0}

        total = _drain_projection_outbox(dispatch, batch=50, budget_seconds=60, clock=lambda: 0)
        self.assertEqual(total, {'claimed': 107, 'sent': 107, 'failed': 0})
        self.assertEqual(calls, [50, 50, 50])

        ticks = iter([0, 61])
        total = _drain_projection_outbox(
            lambda *, limit: {'claimed': limit, 'sent': limit, 'failed': 0},
            batch=50, budget_seconds=60, clock=lambda: next(ticks),
        )
        self.assertEqual(total['claimed'], 50)

    def test_projection_outbox_cleanup_removes_only_a_bounded_expired_batch(self):
        from games.daily.projection.outbox import dispatch_actor_projection_outbox

        now = timezone.now()
        expired = DailyResultProjectionRefreshOutbox.objects.bulk_create([
            DailyResultProjectionRefreshOutbox(
                game=self.game, task_group=self.group,
                actor_type='anon', actor_key='expired-{}'.format(index),
                status='sent', sent_at=now - timedelta(days=31),
            )
            for index in range(501)
        ])
        fresh = DailyResultProjectionRefreshOutbox.objects.create(
            game=self.game, task_group=self.group,
            actor_type='anon', actor_key='fresh', status='sent', sent_at=now,
        )

        self.assertEqual(
            dispatch_actor_projection_outbox(limit=0, now=now),
            {'claimed': 0, 'sent': 0, 'failed': 0},
        )
        self.assertEqual(DailyResultProjectionRefreshOutbox.objects.count(), 2)
        self.assertTrue(DailyResultProjectionRefreshOutbox.objects.filter(pk=expired[-1].pk).exists())
        dispatch_actor_projection_outbox(limit=0, now=now)
        self.assertEqual(
            list(DailyResultProjectionRefreshOutbox.objects.values_list('pk', flat=True)),
            [fresh.pk],
        )

    def test_projection_outbox_keeps_string_team_primary_key(self):
        from games.daily.projection.outbox import dispatch_actor_projection_outbox

        team = Team.objects.create(name='projection-team-actor', project_id='sections')
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, team=team,
            text='answer', status='Ok', points=7,
        )

        result = dispatch_actor_projection_outbox(limit=10)

        self.assertEqual(result['sent'], 1)
        projection = DailyResultProjection.objects.get(game=self.game, task_group=self.group)
        self.assertEqual(projection.team_id, team.pk)

    @patch.dict(os.environ, {
        'PROJECTION_REFRESH_EVENTS': '1',
        'PROJECTION_REFRESH_SQS_QUEUE_URL': 'https://example/interoves-background',
    })
    @patch('games.realtime.projection.boto3.client')
    def test_actor_event_publishes_the_release_and_worker_refreshes_it(self, client):
        from games.realtime.projection import run_named_projection_refresh

        send = client.return_value.send_message
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                Attempt.manager.create(
                    task=task, game=self.game, anon_key='event-hook',
                    text='answer', status='Ok', points=7,
                )
                schedule_actor_projection(self.game, self.group, anon_key='event-hook')
            with transaction.atomic():
                schedule_actor_projection(self.game, self.group, anon_key='event-hook')
        self.assertEqual(send.call_count, 1)
        body = json.loads(send.call_args.kwargs['MessageBody'])
        self.assertEqual(body['type'], 'projection.refresh')
        self.assertEqual(body['payload'], {
            'game_id': self.game.pk,
            'task_group_id': self.group.pk,
            'mode': 'actor',
        })
        self.assertNotIn('event-hook', send.call_args.kwargs['MessageBody'])
        self.assertFalse(DailyResultProjection.objects.exists())

        status = run_named_projection_refresh(
            game_id=self.game.pk, task_group_id=self.group.pk, mode='actor',
        )
        self.assertEqual(status, 'ok')
        self.assertEqual(DailyResultProjection.objects.get().score, Decimal('7'))
        self.assertFalse(DailyResultProjectionDirtyActor.objects.exists())

    @patch.dict(os.environ, {'PROJECTION_REFRESH_EVENTS': '1'}, clear=False)
    @patch('games.realtime.projection.boto3.client')
    def test_missing_projection_queue_does_not_stick_refresh_marker(self, client):
        from games.realtime.projection import (
            _cache,
            _mark_key,
            clear_projection_refresh_mark,
            publish_projection_refresh,
        )

        clear_projection_refresh_mark(self.game.pk, self.group.pk)
        with patch.dict(os.environ, {'PROJECTION_REFRESH_SQS_QUEUE_URL': ''}, clear=False):
            self.assertFalse(publish_projection_refresh(
                self.game.pk, self.group.pk, mode='full',
            ))
        self.assertIsNone(_cache().get(_mark_key(self.game.pk, self.group.pk)))

        with patch.dict(os.environ, {
            'PROJECTION_REFRESH_SQS_QUEUE_URL': 'https://example/interoves-background',
        }, clear=False):
            self.assertTrue(publish_projection_refresh(
                self.game.pk, self.group.pk, mode='full',
            ))
        self.assertEqual(client.return_value.send_message.call_count, 1)
        clear_projection_refresh_mark(self.game.pk, self.group.pk)

    @patch.dict(os.environ, {
        'PROJECTION_REFRESH_EVENTS': '',
        'PROJECTION_REFRESH_SQS_QUEUE_URL': 'https://example/interoves-background',
    }, clear=False)
    @patch('games.realtime.projection.boto3.client')
    def test_worker_repair_publishes_without_the_events_flag(self, client):
        from games.realtime.projection import clear_projection_refresh_mark, publish_projection_refresh

        clear_projection_refresh_mark(self.game.pk, self.group.pk)
        self.assertFalse(publish_projection_refresh(self.game.pk, self.group.pk, mode='full'))
        client.return_value.send_message.assert_not_called()
        self.assertTrue(publish_projection_refresh(
            self.game.pk, self.group.pk, mode='full', ignore_events_flag=True,
        ))
        self.assertEqual(client.return_value.send_message.call_count, 1)
        clear_projection_refresh_mark(self.game.pk, self.group.pk)

    def test_actor_projection_skips_unlinked_group_without_breaking_commit(self):
        game = Game.objects.create(
            id='unlinked_projection_test', name='Unlinked projection test', author='test',
            author_extra='', project_id='sections', is_ready=True,
        )
        group = TaskGroup.objects.create(label='unlinked projection group')
        task = Task.objects.create(
            task_group=group, number='1', task_type='default', points=1,
            checker_data='answer', text='Question',
        )
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                Attempt.manager.create(
                    task=task, game=game, anon_key='unlinked-hook',
                    text='answer', status='Ok', points=1,
                )
                schedule_actor_projection(game, group, anon_key='unlinked-hook')
        self.assertFalse(DailyResultProjection.objects.exists())

    def _projection_rows(self):
        return list(
            DailyResultProjection.objects.filter(game=self.game, task_group=self.group)
            .values('actor_type', 'actor_key', 'score', 'is_prepublication')
            .order_by('actor_type', 'actor_key')
        )

    def test_anon_claim_invalidates_and_full_refreshes_projection(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        anon_key = 'identity-transition-anon'
        Attempt.manager.create(
            task=task, game=self.game, anon_key=anon_key,
            text='answer', status='Ok', points=7,
        )
        refresh_daily_result_projection(self.game, self.group)
        self.assertEqual(self._projection_rows()[0]['actor_type'], 'anon')
        previous_revision = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        ).source_revision

        user = User.objects.create_user('claimed-user', 'claimed@example.com', 'secret')
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                result = claim_and_migrate_anon_history(user, anon_key)
        self.assertEqual(result['status'], 'ok')
        state = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        )
        state.refresh_from_db()
        self.assertGreater(state.source_revision, previous_revision)
        self.assertTrue(state.is_valid)
        self.assertFalse(state.full_refresh_required)
        self.assertEqual(
            self._projection_rows(),
            [{'actor_type': 'user', 'actor_key': str(user.pk), 'score': 7,
              'is_prepublication': False}],
        )
        self.assertFalse(DailyResultProjection.objects.filter(anon_key=anon_key).exists())
        self.assertTrue(AnonAccountClaim.objects.filter(anon_key=anon_key, user=user).exists())

    def test_anon_claim_with_existing_user_rebuilds_one_canonical_representation(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        anon_key = 'identity-transition-existing'
        user = User.objects.create_user('existing-user', 'existing@example.com', 'secret')
        Attempt.manager.create(
            task=task, game=self.game, anon_key=anon_key,
            text='answer', status='Ok', points=5,
        )
        Attempt.manager.create(
            task=task, game=self.game, user=user,
            text='answer', status='Ok', points=8,
        )
        refresh_daily_result_projection(self.game, self.group)
        self.assertEqual(len(self._projection_rows()), 2)

        with self.captureOnCommitCallbacks(execute=True):
            result = claim_and_migrate_anon_history(user, anon_key)
        self.assertEqual(result['status'], 'ok')
        state = DailyResultProjectionState.objects.get(game=self.game, task_group=self.group)
        self.assertTrue(state.is_valid)
        self.assertEqual(len(self._projection_rows()), 1)
        self.assertFalse(DailyResultProjection.objects.filter(anon_key=anon_key).exists())
        canonical = _canonical_group_results(self.game, self.group)
        self.assertEqual(len(canonical), 1)
        row = self._projection_rows()[0]
        self.assertEqual((row['actor_type'], row['actor_key'], row['score']),
                         ('user', str(user.pk), canonical[('user', user.pk)]['score']))

    def test_claim_refresh_failure_leaves_state_invalid_for_reconciliation(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        anon_key = 'identity-transition-failure'
        Attempt.manager.create(
            task=task, game=self.game, anon_key=anon_key,
            text='answer', status='Ok', points=7,
        )
        refresh_daily_result_projection(self.game, self.group)
        user = User.objects.create_user('failed-claim', 'failed@example.com', 'secret')
        with patch(
            'games.daily.projection.materialize.refresh_daily_result_projection',
            side_effect=RuntimeError('refresh failed'),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                result = claim_and_migrate_anon_history(user, anon_key)
        self.assertEqual(result['status'], 'ok')
        state = DailyResultProjectionState.objects.get(game=self.game, task_group=self.group)
        self.assertFalse(state.is_valid)
        self.assertTrue(state.full_refresh_required)
        self.assertTrue(AnonAccountClaim.objects.filter(anon_key=anon_key, user=user).exists())

    def test_historical_stale_anon_row_is_found_and_repaired_by_full_reconciliation(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        anon_key = 'historical-stale-anon'
        user = User.objects.create_user('historical-user', 'historical@example.com', 'secret')
        attempt = Attempt.manager.create(
            task=task, game=self.game, anon_key=anon_key,
            text='answer', status='Ok', points=7,
        )
        refresh_daily_result_projection(self.game, self.group)
        AnonAccountClaim.objects.create(anon_key=anon_key, user=user)
        Attempt.manager.filter(pk=attempt.pk).update(user=user, anon_key=None)

        self.assertTrue(DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        ).is_valid)
        from games.daily.completion.targeted_completion_reconciliation import completion_pairs_for_actor
        self.assertIn(
            (self.game.pk, self.group.pk),
            completion_pairs_for_actor(anon_key=anon_key),
        )
        with self.captureOnCommitCallbacks(execute=True):
            schedule_full_projection_refresh(self.game, self.group)
        self.assertFalse(DailyResultProjection.objects.filter(anon_key=anon_key).exists())
        self.assertTrue(DailyResultProjection.objects.filter(
            game=self.game, task_group=self.group, user=user,
        ).exists())

    def test_rebuild_command_dry_run_then_idempotent_apply(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=1,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='command-actor', text='answer',
            status='Ok', points=1,
        )
        call_command('rebuild_daily_result_summaries', game=self.game.pk, stdout=StringIO())
        self.assertFalse(DailyResultProjection.objects.exists())
        call_command('rebuild_daily_result_summaries', game=self.game.pk, apply=True, stdout=StringIO())
        first_count = DailyResultProjection.objects.count()
        self.assertEqual(first_count, 1)
        call_command('rebuild_daily_result_summaries', game=self.game.pk, apply=True, stdout=StringIO())
        self.assertEqual(DailyResultProjection.objects.count(), first_count)

    def test_reconciliation_reports_missing_extra_wrong_score_and_stale_version_read_only(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        with self.captureOnCommitCallbacks(execute=True):
            Attempt.manager.create(task=task, game=self.game, anon_key='reconcile-a', text='answer', status='Ok', points=7)
            Attempt.manager.create(task=task, game=self.game, anon_key='reconcile-b', text='answer', status='Ok', points=8)
        from games.daily.projection.outbox import dispatch_actor_projection_outbox
        dispatch_actor_projection_outbox(limit=20)
        # Build an intentionally mismatched projection after processing its wake-ups.
        DailyResultProjection.objects.all().delete()
        DailyResultProjection.objects.create(
            game=self.game, task_group=self.group, actor_type='anon',
            actor_key='reconcile-a', anon_key='reconcile-a', score=6,
        )
        DailyResultProjection.objects.create(
            game=self.game, task_group=self.group, actor_type='anon',
            actor_key='reconcile-orphan', anon_key='reconcile-orphan', score=2,
        )
        state = DailyResultProjectionState.objects.get(
            game=self.game, task_group=self.group,
        )
        state.adapter_version = 0
        state.save(update_fields=['adapter_version'])
        output = StringIO()
        call_command('rebuild_daily_result_summaries', game=self.game.pk, reconcile=True, stdout=output)
        self.assertIn('missing=1 extra=1 score_mismatch=1 stale_version=True', output.getvalue())
        self.assertEqual(DailyResultProjection.objects.count(), 2)
        state.refresh_from_db()
        self.assertEqual(state.adapter_version, 0)

    def test_reconciliation_can_audit_task_cells(self):
        task = Task.objects.create(
            task_group=self.group, number='1', task_type='default', points=10,
            checker_data='answer', text='Question',
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='task-audit-actor',
            text='answer', status='Ok', points=10,
        )
        refresh_daily_result_projection(self.game, self.group)
        output = StringIO()
        call_command(
            'rebuild_daily_result_summaries',
            game=self.game.pk, reconcile=True, task_cells=True, stdout=output,
        )
        self.assertIn('task_cell_mismatch=0', output.getvalue())

    def test_sql_eligibility_excludes_author_cell_but_keeps_actor_other_release(self):
        from games.results.standings.aggregate_leaderboard import build_aggregate_page

        second = TaskGroup.objects.create(label='projection second group')
        GameTaskGroup.objects.create(game=self.game, task_group=second, number='2', name='Release 2')
        task_a = Task.objects.create(task_group=self.group, number='1', task_type='default', points=10, checker_data='x', text='x')
        task_b = Task.objects.create(task_group=second, number='1', task_type='default', points=10, checker_data='x', text='x')
        user = User.objects.create_user(username='projection-author')
        profile = Profile.objects.create(user=user, first_name='Author', last_name='Player')
        hidden_user = User.objects.create_user(username='projection-hidden')
        Profile.objects.create(user=hidden_user, first_name='Hidden', last_name='Player', is_hidden=True)
        self.group.authors.add(profile)
        Attempt.manager.create(task=task_a, game=self.game, user=user, text='x', status='Ok', points=8)
        Attempt.manager.create(task=task_b, game=self.game, user=user, text='x', status='Ok', points=7)
        Attempt.manager.create(task=task_b, game=self.game, user=hidden_user, text='x', status='Ok', points=10)
        Attempt.manager.create(task=task_b, game=self.game, anon_key='prepub-actor', text='x', status='Ok', points=9)
        refresh_daily_result_projection(self.game, self.group)
        refresh_daily_result_projection(self.game, second)
        DailyResultProjection.objects.filter(
            game=self.game, task_group=second, anon_key='prepub-actor',
        ).update(is_prepublication=True)
        request = RequestFactory().get('/projection_test/results/')
        request.user = AnonymousUser()
        request.session = {}
        result = build_aggregate_page(request, self.game)
        self.assertEqual(len(result['aggregate_rows']), 1)
        row = result['aggregate_rows'][0]
        self.assertEqual(row['score'], Decimal('7'))
        self.assertEqual(row['played'], 1)
        self.assertEqual(set(row['cells']), {GameTaskGroup.objects.get(game=self.game, task_group=second).pk})


class ProjectionAggregatePerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='sections')
        CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')
        for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})

    def test_thirty_release_120_actor_pages_use_page_sized_sql_results(self):
        from games.results.standings.aggregate_leaderboard import build_aggregate_page

        game = Game.objects.create(
            id='projection_perf_test', name='Projection perf', author='test', author_extra='',
            project_id='sections', is_ready=True,
        )
        groups = [TaskGroup(label='perf-{}'.format(i)) for i in range(1, 31)]
        TaskGroup.objects.bulk_create(groups)
        links = [GameTaskGroup(game=game, task_group=group, number=str(i), name='Release {}'.format(i)) for i, group in enumerate(groups, 1)]
        GameTaskGroup.objects.bulk_create(links)
        tasks = [Task(task_group=group, number='1', task_type='default', points=1, checker_data='x', text='Question') for group in groups]
        Task.objects.bulk_create(tasks)
        actors = ['perf-anon-{:03}'.format(i) for i in range(120)]
        hidden = HiddenAnonKey.objects.create(anon_key=actors[-1])
        attempts = []
        for actor_n, anon_key in enumerate(actors[:-1]):
            for release_n, task in enumerate(tasks):
                if (actor_n + release_n) % 17 == 0:
                    continue
                attempts.append(Attempt(
                    task=task, game=game, anon_key=anon_key, text='x', status='Ok', points=1,
                ))
        Attempt.manager.bulk_create(attempts, batch_size=500)
        for group in groups:
            refresh_daily_result_projection(game, group)

        factory = RequestFactory()
        def page(path):
            request = factory.get(path)
            request.user = AnonymousUser()
            request.session = {}
            return request

        with CaptureQueriesContext(connection) as ten_release_queries:
            ten = build_aggregate_page(page('/projection_perf_test/results/?limit=10'), game)
        with CaptureQueriesContext(connection) as first_queries:
            first = build_aggregate_page(page('/projection_perf_test/results/?limit=30'), game)
        with CaptureQueriesContext(connection) as second_queries:
            second = build_aggregate_page(page('/projection_perf_test/results/?limit=30&page=2'), game)
        self.assertEqual(len(first['aggregate_columns']), 30)
        self.assertEqual(len(ten['aggregate_columns']), 10)
        self.assertEqual(first['aggregate_page'].paginator.count, 119)
        self.assertEqual(len(first['aggregate_rows']), 50)
        self.assertEqual(len(second['aggregate_rows']), 50)
        oracle = {}
        for item in DailyResultProjection.objects.filter(game=game).values('actor_key', 'task_group_id', 'score'):
            data = oracle.setdefault(item['actor_key'], {'score': Decimal('0'), 'played': 0, 'cells': {}})
            data['score'] += item['score']
            data['played'] += 1
            data['cells'][item['task_group_id']] = item['score']
        ordered = sorted(oracle, key=lambda actor_key: (-oracle[actor_key]['score'], actor_key))
        expected_rank = {}
        prior = object()
        rank = 0
        for index, actor_key in enumerate(ordered, 1):
            if oracle[actor_key]['score'] != prior:
                rank = index
                prior = oracle[actor_key]['score']
            expected_rank[actor_key] = rank
        for index, row in enumerate(first['aggregate_rows'] + second['aggregate_rows']):
            anon_key = row['actor'].anon_key
            self.assertEqual(row['score'], oracle[anon_key]['score'])
            self.assertEqual(row['played'], oracle[anon_key]['played'])
            self.assertEqual(row['place'], expected_rank[anon_key], '{} score={} place={} expected={}'.format(anon_key, row['score'], row['place'], expected_rank[anon_key]))
            self.assertEqual(len(row['cells']), len(oracle[anon_key]['cells']))
        self.assertLessEqual(sum(len(row['cells']) for row in first['aggregate_rows']), 50 * 30)
        self.assertEqual(len(first_queries), 9)
        self.assertEqual(len(second_queries), 9)
        self.assertEqual(len(ten_release_queries), 9)
        self.assertEqual(len(first_queries), len(second_queries))
        from games.results.standings.aggregate_leaderboard import _build_legacy_aggregate_page
        legacy_first = _build_legacy_aggregate_page(page('/projection_perf_test/results/?limit=30'), game)
        legacy_second = _build_legacy_aggregate_page(page('/projection_perf_test/results/?limit=30&page=2'), game)
        new_rows = first['aggregate_rows'] + second['aggregate_rows']
        legacy_rows = list(legacy_first['aggregate_rows']) + list(legacy_second['aggregate_rows'])
        def normalized(row):
            actor_key = row['actor'].anon_key
            return (
                actor_key, row['score'], row['played'], row['place'],
                {link_id: value for link_id, value in row['cells'].items()},
            )
        self.assertEqual([normalized(row) for row in new_rows], [normalized(row) for row in legacy_rows])
        hidden.delete()
