from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from games.identity.merge.anon_queue import (
    claim_next_merge_job,
    enqueue_anonymous_merge,
    process_merge_job,
    publish_unmarked_due_merge_jobs,
    retry_merge_job,
    run_anonymous_merge_queue,
    run_named_merge_job,
)
from games.models import (
    AnonymousMergeJob,
    AnonymousMergeReconcileItem,
    Attempt,
    CheckerType,
    Game,
    HTMLPage,
    Profile,
    Project,
    Task,
    TaskGroup,
)
from games.ops.analytics.identity import attach_anon_cookie


class AnonymousMergeQueueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='sections', defaults={})
        for name in (
            'Правила Десяточки',
            'Правила турнирного режима',
            'Правила тренировочного режима',
        ):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
        checker = CheckerType.objects.get_or_create(pk='equals')[0]
        cls.game = Game.objects.create(
            id='anonymous_merge_queue_test',
            name='Anonymous merge queue',
            author='test',
            author_extra='',
            project_id='sections',
            is_ready=True,
        )
        cls.groups = []
        cls.tasks = []
        for number in range(3):
            group = TaskGroup.objects.create(label='merge-queue-group-{}'.format(number))
            task = Task.objects.create(
                task_group=group,
                number='1',
                checker=checker,
                points=1,
                answer='ok',
            )
            cls.groups.append(group)
            cls.tasks.append(task)
        cls.user = User.objects.create_user('merge_queue_user', 'merge-queue@example.com', 'secret')
        Profile.objects.create(user=cls.user, first_name='Q', last_name='U')

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='merge_queue_user', password='secret'))

    def _key(self, suffix='main'):
        return 'merge-queue-{}-{}'.format(self._testMethodName, suffix)[:64]

    def _enqueue(self, key=None):
        key = key or self._key()
        attach_anon_cookie(self.client, key)
        job, status = enqueue_anonymous_merge(self.user, key)
        self.assertEqual(status, 'ok')
        return job

    def _drain(self, job, *, max_operations=100):
        claimed = claim_next_merge_job(worker='test')
        self.assertIsNotNone(claimed)
        claimed_job, token = claimed
        self.assertEqual(claimed_job.pk, job.pk)
        process_merge_job(claimed_job, token, max_operations=max_operations)
        job.refresh_from_db()
        return job

    @patch('games.ops.telegram.bot.notify.publish_admin_alert', return_value=True)
    @patch('games.identity.merge.anon_queue.migrate_anon_history_step', side_effect=RuntimeError('boom'))
    def test_admin_is_alerted_only_when_job_exhausts_retries(self, _step, publish):
        key = self._key('alert')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        AnonymousMergeJob.objects.filter(pk=job.pk).update(stage=AnonymousMergeJob.STAGE_MOVING)

        with self.captureOnCommitCallbacks(execute=True):
            job = self._drain(job)
        self.assertEqual(job.status, AnonymousMergeJob.STATUS_PENDING)
        publish.assert_not_called()

        AnonymousMergeJob.objects.filter(pk=job.pk).update(attempt_count=7, next_attempt_at=None)
        with self.captureOnCommitCallbacks(execute=True):
            job = self._drain(job)
        self.assertEqual(job.status, AnonymousMergeJob.STATUS_FAILED)
        publish.assert_called_once()
        kwargs = publish.call_args.kwargs
        self.assertEqual(kwargs['alert'], 'merge_job_failed')
        self.assertIn(str(job.pk), kwargs['dedupe_key'])
        self.assertIn('/support/actor/user/{}/'.format(self.user.pk), kwargs['payload']['text'])
        self.assertIn('boom', kwargs['payload']['text'])

    def test_http_claim_is_fast_and_returns_persistent_job(self):
        key = self._key('http')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='ok', status='Ok')
        attach_anon_cookie(self.client, key)

        response = self.client.post(reverse('new_migrate_anon_attempts'), {'anon_key': key})

        self.assertEqual(response.status_code, 202)
        payload = response.json()
        self.assertTrue(payload['queued'])
        self.assertEqual(AnonymousMergeJob.objects.get(pk=payload['job']['id']).status, 'pending')
        self.assertEqual(Attempt.manager.filter(anon_key=key).count(), 1)

    def test_1200_submissions_bulk_move_and_resume(self):
        key = self._key('large')
        Attempt.manager.bulk_create([
            Attempt(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
            for _ in range(1201)
        ])
        job = self._enqueue(key)

        self.assertEqual(job.total_submissions, 0)
        job = self._drain(job)

        self.assertEqual(job.status, AnonymousMergeJob.STATUS_COMPLETED)
        self.assertEqual(job.total_submissions, 1201)
        self.assertEqual(job.moved_submissions, 1201)
        self.assertEqual(job.completed_reconciliation_units, 1)
        self.assertFalse(Attempt.manager.filter(anon_key=key).exists())
        self.assertEqual(Attempt.manager.filter(user=self.user, task=self.tasks[0]).count(), 1201)

    def test_many_reconciliation_units_are_materialized_once(self):
        key = self._key('units')
        Attempt.manager.bulk_create([
            Attempt(anon_key=key, task=task, game=self.game, text='x', status='Wrong')
            for task in self.tasks for _ in range(2)
        ])
        job = self._enqueue(key)
        job = self._drain(job)

        self.assertEqual(job.total_reconciliation_units, 3)
        self.assertEqual(AnonymousMergeReconcileItem.objects.filter(job=job).count(), 3)
        self.assertEqual(AnonymousMergeReconcileItem.objects.filter(job=job, status='completed').count(), 3)

    def test_duplicate_claim_reuses_one_job(self):
        key = self._key('duplicate')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        first, first_status = enqueue_anonymous_merge(self.user, key)
        second, second_status = enqueue_anonymous_merge(self.user, key)

        self.assertEqual((first_status, second_status), ('ok', 'ok'))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(AnonymousMergeJob.objects.filter(anon_key=key).count(), 1)

    def test_same_job_cannot_be_claimed_by_two_runners(self):
        key = self._key('runner')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        _job = self._enqueue(key)

        first = claim_next_merge_job(worker='one')
        first[0].refresh_from_db()
        self.assertGreater(first[0].claimed_until, timezone.now())
        self.assertIsNotNone(first)
        self.assertIsNone(claim_next_merge_job(worker='two'))

    def test_expired_lease_can_be_resumed(self):
        key = self._key('lease')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        first = claim_next_merge_job(worker='one')
        self.assertIsNotNone(first)
        AnonymousMergeJob.objects.filter(pk=job.pk).update(
            claimed_until=timezone.now() - timedelta(seconds=1),
        )

        second = claim_next_merge_job(worker='two')

        self.assertIsNotNone(second)
        self.assertNotEqual(first[1], second[1])

    def test_retry_after_worker_exception(self):
        key = self._key('retry')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        from games.identity.merge.anon_queue import migrate_anon_history_step as original
        with patch(
            'games.identity.merge.anon_queue.migrate_anon_history_step',
            side_effect=RuntimeError('temporary'),
        ):
            job = self._drain(job, max_operations=2)
        self.assertEqual(job.status, AnonymousMergeJob.STATUS_PENDING)
        AnonymousMergeJob.objects.filter(pk=job.pk).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        with patch('games.identity.merge.anon_queue.migrate_anon_history_step', side_effect=original):
            job = self._drain(job)
        self.assertEqual(job.status, AnonymousMergeJob.STATUS_COMPLETED)

    def test_successful_batches_do_not_use_up_retry_budget(self):
        # A long guest history needs dozens of claims; the first error after
        # them must still be retried, not reported as exhausted.
        key = self._key('budget')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        AnonymousMergeJob.objects.filter(pk=job.pk).update(attempt_count=40)

        job = self._drain(job, max_operations=2)

        self.assertEqual(job.status, AnonymousMergeJob.STATUS_RUNNING)
        self.assertEqual(job.attempt_count, 0)

    def test_finalize_moves_guest_rows_written_after_their_step(self):
        key = self._key('late')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        claimed_job, token = claim_next_merge_job(worker='test')
        while job.stage != AnonymousMergeJob.STAGE_FINALIZING:
            process_merge_job(claimed_job, token, max_operations=1)
            job.refresh_from_db()
            self.assertEqual(job.status, AnonymousMergeJob.STATUS_RUNNING)
        # A second guest tab answers while the merge is finishing.
        Attempt.manager.create(anon_key=key, task=self.tasks[1], game=self.game, text='ok', status='Ok')

        for _ in range(3):
            process_merge_job(claimed_job, token, max_operations=100)
            job.refresh_from_db()
            if job.status != AnonymousMergeJob.STATUS_RUNNING:
                break

        self.assertEqual(job.status, AnonymousMergeJob.STATUS_COMPLETED, job.last_error)
        self.assertFalse(Attempt.manager.filter(anon_key=key).exists())
        self.assertEqual(Attempt.manager.filter(user=self.user, task=self.tasks[1]).count(), 1)
        self.assertEqual(job.moved_submissions, 2)
        self.assertEqual(job.total_reconciliation_units, 2)
        self.assertEqual(
            AnonymousMergeReconcileItem.objects.filter(job=job, status='completed').count(), 2,
        )

    def test_retry_resets_exhausted_reconcile_items(self):
        key = self._key('retry-item')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        item = AnonymousMergeReconcileItem.objects.create(
            job=job,
            game=self.game,
            task_group=self.groups[0],
            status=AnonymousMergeReconcileItem.STATUS_FAILED,
            attempt_count=5,
            last_error='temporary failure',
        )
        job.status = AnonymousMergeJob.STATUS_FAILED
        job.save(update_fields=['status', 'updated_at'])

        retried = retry_merge_job(self.user, job.pk)

        self.assertEqual(retried.status, AnonymousMergeJob.STATUS_PENDING)
        item.refresh_from_db()
        self.assertEqual(item.status, AnonymousMergeReconcileItem.STATUS_PENDING)
        self.assertEqual(item.attempt_count, 0)
        self.assertEqual(item.last_error, '')

    def test_status_endpoint_is_user_scoped_and_reports_actual_counters(self):
        key = self._key('status')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)

        response = self.client.get(reverse('new_anon_merge_job_status', kwargs={'job_id': job.id}))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['job']['total_submissions'], 0)
        self.assertIn('progress', response.json()['job'])
        self.assertIn('no-cache', response.headers['Cache-Control'])

    def test_status_endpoint_does_not_expose_job_to_another_user(self):
        key = self._key('scoped')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        other = User.objects.create_user('other_merge_queue_user', password='secret')
        other_client = Client()
        self.assertTrue(other_client.login(username=other.username, password='secret'))

        response = other_client.get(reverse('new_anon_merge_job_status', kwargs={'job_id': job.id}))

        self.assertEqual(response.status_code, 404)

    def test_status_endpoint_returns_404_for_unknown_job(self):
        response = self.client.get(reverse(
            'new_anon_merge_job_status',
            kwargs={'job_id': '00000000-0000-0000-0000-000000000000'},
        ))

        self.assertEqual(response.status_code, 404)

    def test_current_status_endpoint_is_empty_when_user_has_no_active_job(self):
        response = self.client.get(reverse('new_anon_merge_job_current'))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')

    def test_current_status_endpoint_returns_active_job_for_recovery(self):
        key = 'current-recovery'
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)

        response = self.client.get(reverse('new_anon_merge_job_current'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['job']['id'], str(job.id))

    def test_reconcile_item_unique_constraint(self):
        key = self._key('unique')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        AnonymousMergeReconcileItem.objects.create(job=job, game=self.game, task_group=self.groups[0])
        with self.assertRaises(Exception):
            AnonymousMergeReconcileItem.objects.create(job=job, game=self.game, task_group=self.groups[0])

    def test_named_runner_does_not_steal_a_live_lease(self):
        key = self._key('named-lease')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        claimed = claim_next_merge_job(worker='cron')
        self.assertIsNotNone(claimed)
        attempts = AnonymousMergeJob.objects.get(pk=job.pk).attempt_count

        result = run_named_merge_job(str(job.pk), worker='identity')

        self.assertEqual(result['status'], 'skipped_locked')
        self.assertEqual(AnonymousMergeJob.objects.get(pk=job.pk).attempt_count, attempts)

    def test_cron_skips_a_job_already_sent_to_sqs(self):
        from games.identity.merge.events import mark_merge_event
        key = self._key('event-owned')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        mark_merge_event(job.pk)
        self.assertIsNone(claim_next_merge_job(worker='cron'))
        self.assertEqual(AnonymousMergeJob.objects.get(pk=job.pk).status, AnonymousMergeJob.STATUS_PENDING)

    def test_cron_recovers_a_stale_event_marker(self):
        from games.identity.merge.anon_queue import MERGE_EVENT_RETRY_AFTER
        from games.identity.merge.events import mark_merge_event

        key = self._key('stale-event')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        mark_merge_event(job.pk)
        AnonymousMergeJob.objects.filter(pk=job.pk).update(
            updated_at=timezone.now() - MERGE_EVENT_RETRY_AFTER - timedelta(seconds=1),
        )

        with patch(
            'games.identity.merge.events.publish_anonymous_merge_event',
            return_value=True,
        ) as publish:
            self.assertEqual(publish_unmarked_due_merge_jobs(limit=1), 1)

        publish.assert_called_once_with(job.pk)

    def test_enqueue_schedules_an_event_after_commit(self):
        from games.identity.merge.events import publish_anonymous_merge_event
        key = self._key('event-schedule')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        with patch(
            'games.identity.merge.events.publish_anonymous_merge_event',
            wraps=publish_anonymous_merge_event,
        ) as publish, self.captureOnCommitCallbacks(execute=True), patch.dict(
            'os.environ', {'ANONYMOUS_MERGE_EVENTS': '1', 'ANONYMOUS_MERGE_SQS_QUEUE_URL': ''}, clear=False,
        ):
            job = self._enqueue(key)
        publish.assert_called_once_with(job.pk)

    def test_unknown_named_job_is_missing(self):
        result = run_named_merge_job('22222222-2222-2222-2222-222222222222', worker='identity')
        self.assertEqual(result['status'], 'missing')

    def test_reconcile_publishes_only_unmarked_due_jobs(self):
        from games.identity.merge.anon_queue import publish_unmarked_due_merge_jobs
        from games.identity.merge.events import mark_merge_event
        Attempt.manager.create(anon_key='finder-leased', task=self.tasks[0], game=self.game, text='x', status='Wrong')
        leased = self._enqueue('finder-leased')
        self.assertIsNotNone(claim_next_merge_job(worker='cron'))
        Attempt.manager.create(anon_key='finder-owned', task=self.tasks[0], game=self.game, text='x', status='Wrong')
        owned = self._enqueue('finder-owned')
        mark_merge_event(owned.pk)
        Attempt.manager.create(anon_key='finder-due', task=self.tasks[0], game=self.game, text='x', status='Wrong')
        due = self._enqueue('finder-due')
        with patch(
            'games.identity.merge.events.publish_anonymous_merge_event',
            return_value=True,
        ) as publish:
            published = publish_unmarked_due_merge_jobs(limit=5)
        self.assertEqual(published, 1)
        publish.assert_called_once_with(due.pk)
        self.assertEqual(AnonymousMergeJob.objects.get(pk=leased.pk).status, AnonymousMergeJob.STATUS_RUNNING)

    def test_cron_releases_the_lease_when_events_chain(self):
        key = self._key('cron-handoff')
        Attempt.manager.create(anon_key=key, task=self.tasks[0], game=self.game, text='x', status='Wrong')
        job = self._enqueue(key)
        with patch('games.identity.merge.anon_queue.process_merge_job'), patch(
            'games.identity.merge.anon_queue._continue_named_merge_job',
        ) as chain, patch.dict('os.environ', {'ANONYMOUS_MERGE_EVENTS': '1'}, clear=False):
            processed = run_anonymous_merge_queue(limit=1, worker='cron')
        self.assertEqual(processed, 1)
        job.refresh_from_db()
        self.assertEqual(job.status, AnonymousMergeJob.STATUS_PENDING)
        self.assertIsNone(job.claim_token)
        self.assertIsNone(job.claimed_until)
        chain.assert_called_once()
