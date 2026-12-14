from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from games.models import Game, GameTaskGroup, PlayerStartedGame, TaskGroup
from games.ops.telegram.bot.reports import (
    build_admin_report,
    collect_report_stats,
    format_comparison,
    process_admin_report_tick,
)
from games.ops.telegram.models import TelegramAdminReport

MOSCOW = ZoneInfo('Europe/Moscow')


@override_settings(TELEGRAM_BOT_TOKEN='test-token', TELEGRAM_ADMIN_CHAT_ID='12345')
class TelegramAdminReportTests(TestCase):
    def setUp(self):
        self.game = Game.objects.get(id='ladder')
        self.group = TaskGroup.objects.create(label='ladder:1')
        GameTaskGroup.objects.create(game=self.game, task_group=self.group, number='1', name='Лесенка №1')
        self.user = User.objects.create_user('report-user')
        self.now = datetime(2026, 9, 8, 0, 25, tzinfo=MOSCOW)  # Tuesday: Monday report covers Sunday.

    def _start(self, when, *, user=None, anon_key=None, game_kind='raddle'):
        row = PlayerStartedGame.objects.create(
            game=self.game, task_group=self.group, game_kind=game_kind,
            game_instance_id='{}-{}'.format(game_kind, when.timestamp()),
            user=user, anon_key=anon_key,
        )
        PlayerStartedGame.objects.filter(pk=row.pk).update(started_at=when)

    def test_counts_registered_and_stable_anonymous_players(self):
        self._start(datetime(2026, 9, 7, 12, tzinfo=MOSCOW), user=self.user)
        self._start(datetime(2026, 9, 7, 13, tzinfo=MOSCOW), anon_key='stable-anon')
        stats = collect_report_stats(
            datetime(2026, 9, 7, tzinfo=MOSCOW), datetime(2026, 9, 8, tzinfo=MOSCOW),
        )
        self.assertEqual(stats['players'], 2)
        self.assertEqual(stats['registered_players'], 1)
        self.assertEqual(stats['anonymous_players'], 1)
        self.assertEqual(stats['ladder'], 2)

    def test_daily_report_has_both_comparison_dimensions_and_required_games(self):
        text, kind, _period = build_admin_report(now=self.now)
        self.assertEqual(kind, TelegramAdminReport.REPORT_DAILY)
        self.assertIn('<b>📊 Понедельник, 7 сентября</b>', text)
        self.assertIn('Изменения: к воскресенью · к прошлому понедельнику', text)
        self.assertIn('🪜 Лесенка:', text)
        self.assertIn('🥗 Салатик:', text)
        self.assertIn('🔤 Алфавитка:', text)
        self.assertIn('📰 Цензурка:', text)
        self.assertLess(len(text), 4096)

    def test_monday_sends_sunday_then_the_week_once(self):
        monday = datetime(2026, 9, 7, 0, 25, tzinfo=MOSCOW)
        text, kind, period = build_admin_report(now=monday, kind=TelegramAdminReport.REPORT_WEEKLY)
        self.assertEqual(kind, TelegramAdminReport.REPORT_WEEKLY)
        self.assertIn('<b>📊 Неделя 31 августа — 6 сентября</b>', text)
        self.assertIn('Изменения: к прошлой неделе', text)
        with patch('games.ops.telegram.bot.reports.send_admin_message', return_value=True) as send:
            self.assertEqual(process_admin_report_tick(now=monday), {'sent': 2, 'skipped': 0})
            self.assertEqual(process_admin_report_tick(now=monday.replace(minute=26)), {'sent': 0, 'skipped': 2})
        texts = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(texts), 2)  # no stale bugs in this fixture
        self.assertIn('<b>📊 Воскресенье, 6 сентября</b>', texts[0])
        self.assertIn('Изменения: к субботе · к прошлому воскресенью', texts[0])
        self.assertIn('<b>📊 Неделя 31 августа — 6 сентября</b>', texts[1])
        self.assertEqual(
            sorted(TelegramAdminReport.objects.values_list('report_type', flat=True)),
            [TelegramAdminReport.REPORT_DAILY, TelegramAdminReport.REPORT_WEEKLY],
        )

    def test_monday_week_goes_out_when_the_day_fails(self):
        monday = datetime(2026, 9, 7, 0, 25, tzinfo=MOSCOW)
        TelegramAdminReport.objects.create(
            report_type=TelegramAdminReport.REPORT_DAILY,
            period_start=datetime(2026, 9, 6, tzinfo=MOSCOW), period_end=monday.replace(minute=0),
        )
        with patch('games.ops.telegram.bot.reports.send_admin_message', return_value=True) as send:
            self.assertEqual(process_admin_report_tick(now=monday), {'sent': 1, 'skipped': 1})
        self.assertIn('Неделя', send.call_args_list[0].args[0])

    def test_report_command_builds_day_and_week(self):
        from games.ops.telegram.bot.commands import handle_admin_command

        tuesday = datetime(2026, 9, 8, 15, 0, tzinfo=MOSCOW)
        with patch('django.utils.timezone.now', return_value=tuesday):
            self.assertIn('<b>📊 Понедельник, 7 сентября</b>', handle_admin_command('/report'))
            self.assertIn('<b>📊 Воскресенье, 6 сентября</b>', handle_admin_command('/report 06.09'))
            self.assertIn('<b>📊 Воскресенье, 6 сентября</b>', handle_admin_command('/report 2026-09-06'))
            self.assertIn('<b>📊 Неделя 31 августа — 6 сентября</b>', handle_admin_command('/report week'))
            self.assertIn('<b>📊 Неделя 24–30 августа</b>', handle_admin_command('/report неделя 27.08'))
            self.assertEqual(handle_admin_command('/report 08.09.2026'), 'Этот день ещё не закончился.')
            self.assertEqual(handle_admin_command('/report week 07.09'), 'Эта неделя ещё не закончилась.')
            self.assertIn('Использование', handle_admin_command('/report вчера'))
        self.assertEqual(TelegramAdminReport.objects.count(), 0)

    def test_comparison_format(self):
        self.assertEqual(format_comparison(0, 0), '=')
        self.assertEqual(format_comparison(4, 2), '↑100%')
        self.assertEqual(format_comparison(1, 2), '↓50%')
        self.assertEqual(format_comparison(3, 0), 'новое')
        self.assertEqual(format_comparison(1001, 1000), '↑&lt;1%')
