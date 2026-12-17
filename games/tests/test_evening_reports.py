"""The shared evening-report clock, dedupe, dependency wait and message packing."""
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from games.ops.reports.evening import (
    EveningReport,
    ReportMessage,
    RunOutcome,
    is_due,
    long_report_names,
    pack_messages,
    queue_due_evening_reports,
    queue_report,
    run_evening_report,
    task_date,
)
from games.ops.workers.polling import integration_alert_is_long


def _at(hour, minute, *, day=11):
    """A Moscow wall time on 2026-12-``day`` as an aware UTC datetime."""
    return datetime(2026, 12, day, hour - 3, minute, tzinfo=dt_timezone.utc)


def _report(name, hour, minute, *, resolve=None, run=None, depends_on=(), long=True, window=10):
    return EveningReport(
        name=name,
        hour=hour,
        minute=minute,
        window_minutes=window,
        resolve_target=resolve or (lambda day: SimpleNamespace(task=SimpleNamespace(pk=7), number='5', title='')),
        run=run or (lambda payload: RunOutcome(messages=[ReportMessage('ok')])),
        long=long,
        depends_on=depends_on,
    )


class ClockTests(SimpleTestCase):
    def test_yerevan_window_and_the_midnight_boundary(self):
        # 22:30 Yerevan is 21:30 Moscow.
        self.assertFalse(is_due(_at(21, 29), 22, 30))
        self.assertTrue(is_due(_at(21, 30), 22, 30))
        self.assertTrue(is_due(_at(21, 39), 22, 30))
        self.assertFalse(is_due(_at(21, 40), 22, 30))
        # 23:55 plus 10 minutes is still due just after midnight, Yerevan.
        late = datetime(2026, 12, 11, 20, 2, tzinfo=dt_timezone.utc)  # 00:02 Yerevan on the 12th
        before = datetime(2026, 12, 11, 19, 54, tzinfo=dt_timezone.utc)  # 23:54 Yerevan on the 11th
        inside = datetime(2026, 12, 11, 19, 56, tzinfo=dt_timezone.utc)  # 23:56 Yerevan
        after = datetime(2026, 12, 11, 20, 6, tzinfo=dt_timezone.utc)  # 00:06 Yerevan
        self.assertFalse(is_due(before, 23, 55))
        self.assertTrue(is_due(inside, 23, 55))
        self.assertTrue(is_due(late, 23, 55))
        self.assertFalse(is_due(after, 23, 55))

    def test_the_task_date_is_tomorrow_in_moscow(self):
        # 00:30 Yerevan on the 12th is still the 11th in Moscow, so tomorrow is the 12th.
        moment = datetime(2026, 12, 11, 20, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(task_date(moment).isoformat(), '2026-12-12')
        self.assertEqual(task_date(_at(21, 30)).isoformat(), '2026-12-12')


class QueueTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_one_report_failing_does_not_stop_the_next(self):
        def boom(day):
            raise RuntimeError('db down')

        bad = _report('bad', 22, 0, resolve=boom)
        good = _report('good', 22, 0)
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            queued = queue_due_evening_reports(_at(21, 0), registry=[bad, good])
        self.assertEqual(queued, ['good'])
        self.assertEqual(publish.call_args.args[0].name, 'good')

    def test_a_missing_task_is_reported_once(self):
        report = _report('empty', 22, 0, resolve=lambda day: None, )
        report.missing_text = lambda day: 'пусто'
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            self.assertEqual(queue_due_evening_reports(_at(21, 0), registry=[report]), ['empty'])
            self.assertEqual(queue_due_evening_reports(_at(21, 1), registry=[report]), [])
        self.assertEqual(publish.call_args.args[1]['missing'], 'пусто')
        self.assertEqual(publish.call_count, 1)

    def test_dedupe_is_per_task_date(self):
        report = _report('once', 22, 0)
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            self.assertEqual(queue_due_evening_reports(_at(21, 0), registry=[report]), ['once'])
            self.assertEqual(queue_due_evening_reports(_at(21, 5), registry=[report]), [])
        self.assertEqual(publish.call_count, 1)

    def test_matching_waits_for_homonyms_then_goes_without_them(self):
        homonyms = _report('censorly_homonyms', 22, 15)
        matching = _report('censorly_match', 22, 30, depends_on=('censorly_homonyms',))
        registry = [homonyms, matching]
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            # 22:30 Yerevan, homonyms have not finished.
            self.assertEqual(queue_due_evening_reports(_at(21, 30), registry=registry), [])
            self.assertEqual(queue_due_evening_reports(_at(21, 35), registry=registry), [])
            later = _at(21, 30) + timedelta(minutes=21)
            queued = queue_due_evening_reports(later, registry=registry)
        self.assertEqual(queued, ['censorly_match'])
        self.assertEqual(publish.call_args.args[1]['unmet'], ['censorly_homonyms'])

    def test_matching_runs_as_soon_as_homonyms_finish(self):
        from games.ops.reports.evening import mark_done

        homonyms = _report('censorly_homonyms', 22, 15)
        matching = _report('censorly_match', 22, 30, depends_on=('censorly_homonyms',))
        registry = [homonyms, matching]
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            self.assertEqual(queue_due_evening_reports(_at(21, 30), registry=registry), [])
            mark_done('censorly_homonyms', 7)
            queued = queue_due_evening_reports(_at(21, 31), registry=registry)
        self.assertEqual(queued, ['censorly_match'])
        self.assertNotIn('unmet', publish.call_args.args[1])

    def test_an_unregistered_dependency_does_not_hold_the_report(self):
        report = _report('censorly_match', 22, 30, depends_on=('censorly_homonyms',))
        with patch('games.ops.reports.evening._publish', return_value=True) as publish:
            queued = queue_due_evening_reports(_at(21, 30), registry=[report])
        self.assertEqual(queued, ['censorly_match'])
        self.assertNotIn('unmet', publish.call_args.args[1])

    def test_console_press_is_debounced(self):
        task = SimpleNamespace(pk=3)
        with patch('games.ops.reports.evening.reports', return_value=[_report('censorly_match', 22, 30)]), \
                patch('games.ops.reports.evening._publish', return_value=True) as publish:
            self.assertTrue(queue_report('censorly_match', task, reason='console', number='5'))
            self.assertFalse(queue_report('censorly_match', task, reason='console', number='5'))
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(publish.call_args.args[1]['reason'], 'console')


class PackTests(SimpleTestCase):
    def test_buttons_stay_on_the_section_that_owns_them(self):
        first = ReportMessage('строка\n' * 30)
        buttons = {'inline_keyboard': [[{'text': 'да', 'callback_data': 'ok'}]]}
        second = ReportMessage('кнопки тут', buttons)
        packed = pack_messages([first, second], limit=40)
        self.assertGreater(len(packed), 1)
        self.assertIsNone(packed[0].reply_markup)
        self.assertEqual(packed[-1].text, 'кнопки тут')
        self.assertEqual(packed[-1].reply_markup, buttons)


class RunTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_a_run_marks_the_dependency_done(self):
        report = _report('censorly_homonyms', 22, 15)

        def run(payload):
            return RunOutcome(messages=[ReportMessage('готово')])

        report.run = run
        with patch('games.ops.reports.evening.reports', return_value=[report]), \
                patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True) as send:
            self.assertTrue(run_evening_report({'report': 'censorly_homonyms', 'task_id': 7, 'long': True}))
        send.assert_called_once()
        self.assertTrue(cache.get('evening:done:censorly_homonyms:7'))

    def test_a_failed_delivery_does_not_mark_the_dependency_done(self):
        report = _report('censorly_homonyms', 22, 15, run=lambda payload: RunOutcome(already_sent=True, ok=False))
        with patch('games.ops.reports.evening.reports', return_value=[report]):
            self.assertFalse(run_evening_report({'report': 'censorly_homonyms', 'task_id': 7}))
        self.assertIsNone(cache.get('evening:done:censorly_homonyms:7'))


class HeartbeatTests(SimpleTestCase):
    def test_long_reports_come_from_the_registry(self):
        self.assertIn('censorly_match', long_report_names())
        legacy = '{"type":"telegram.admin_alert","payload":{"alert":"censorly_article_audit","task_id":1}}'
        self.assertTrue(integration_alert_is_long(legacy))
        current = '{"payload":{"alert":"evening_report","report":"censorly_match","long":true}}'
        self.assertTrue(integration_alert_is_long(current))
        short = '{"payload":{"alert":"evening_report","report":"short","long":false}}'
        self.assertFalse(integration_alert_is_long(short))
        other = '{"payload":{"alert":"site_error","text":"x"}}'
        self.assertFalse(integration_alert_is_long(other))
