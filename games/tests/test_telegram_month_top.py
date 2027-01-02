from datetime import date, datetime
from unittest.mock import patch

from django.test import TestCase, override_settings

from games.daily.page.section import MOSCOW
from games.models import Game, Project
from games.ops.telegram.channels import month_top
from games.ops.telegram.channels.month_top import (
    GameBoard,
    MonthTop,
    RankedRow,
    build_caption,
    build_cards,
    process_month_top_tick,
    ranked_top,
)
from games.ops.telegram.images.month_top import card_html
from games.ops.telegram.models import TelegramGameAnnouncement

NOVEMBER = date(2026, 11, 1)


def row(name, time='1:00', attempts='10', anon=False):
    return RankedRow(name=name, is_anon=anon, time_display=time, attempts_display=attempts)


def board(game_id, title, rankings, *, perfect=20, releases=30, players=500, ready=True):
    return GameBoard(game_id, title, perfect, releases, players, rankings, ready)


def sample_top():
    return MonthTop(NOVEMBER, (
        board('ladder', 'Лесенка', (('time', (
            row('Ольга'), row('Askar'), row('Gleb', '2:00'))),)),
        board('salad', 'Салатик', (('time', (
            row('Ольга', '1:18'), row('Алексей', '1:18'), row('Askar', '1:52'), row('Gleb', '2:00'))),)),
        board('censorly', 'Цензурка', (
            ('attempts', (row('Fedor', attempts='1,7'), row('Askar', attempts='5,9'), row('Gleb'))),
            ('time', (row('Askar', '1:24'), row('Gleb', '4:03'), row('Аноним ··d06f', anon=True))),
        )),
    ))


class MonthTopTextTests(TestCase):
    def test_equal_figures_share_a_place(self):
        rows = ranked_top('time', (row('a', '1:18'), row('b', '1:18'), row('c', '1:52'), row('d', '1:52')))
        self.assertEqual([r.rank for r in rows], [1, 1, 3, 3])

    def test_attempt_ties_follow_attempts_not_time(self):
        rows = ranked_top('attempts', (row('a', '1:00', '1,7'), row('b', '9:00', '1,7'), row('c', attempts='3')))
        self.assertEqual([r.rank for r in rows], [1, 1, 3])

    def test_top_is_capped(self):
        rows = ranked_top('time', tuple(row(str(i), '{}:00'.format(i)) for i in range(30)))
        self.assertEqual(len(rows), 15)

    def test_caption_names_leaders_and_ties(self):
        caption = build_caption(sample_top())
        self.assertIn('Лучшие игроки ноября 2026', caption)
        self.assertIn('🥗 Салатик: быстрее всех Ольга и Алексей (1:18)', caption)
        self.assertIn('📰 Цензурка: меньше всех попыток Fedor (1,7), быстрее всех Askar (1:24)', caption)
        self.assertIn('<a href="https://interoves.com/censorly/results/?month=2026-11">цензурка</a>', caption)

    def test_caption_cheers_players_on_every_list(self):
        caption = build_caption(sample_top())
        self.assertIn('Во все 4 списка попали Askar и Gleb.', caption)
        self.assertNotIn('Ольга и', caption.split('Во все')[1])

    def test_cheer_leaves_the_hunt_out_and_says_so(self):
        top = sample_top()
        hunt = board('advent', 'New Year Hunt', (('time', (row('Ольга'),)),))
        caption = build_caption(MonthTop(date(2026, 12, 1), top.boards + (hunt,)))
        self.assertIn('Во все 4 списка (не считая New Year Hunt) попали Askar и Gleb.', caption)
        self.assertNotIn('не считая', build_caption(top))

    def test_cheer_for_one_player(self):
        top = MonthTop(NOVEMBER, tuple(
            board(game_id, title, (('time', (row('Gleb'), row(game_id))),))
            for game_id, title in (('ladder', 'Лесенка'), ('salad', 'Салатик'))))
        self.assertIn('Во всех 2 списках есть Gleb. Кошмар как круто 🔥', build_caption(top))

    def test_long_ties_are_shortened(self):
        top = MonthTop(NOVEMBER, (board('ladder', 'Лесенка', (('time', tuple(
            row('p{}'.format(i)) for i in range(7))),)),))
        self.assertIn('быстрее всех p0, p1, p2 и ещё 4 игрока (1:00)', build_caption(top))

    def test_caption_escapes_names(self):
        top = MonthTop(NOVEMBER, (board('ladder', 'Лесенка', (('time', (row('shrimp <3'),)),)),))
        self.assertIn('shrimp &lt;3', build_caption(top))

    def test_caption_fits_an_album(self):
        long_names = tuple(
            row('Очень длинное имя игрока номер {}'.format(i), '{}:00'.format(i), str(i))
            for i in range(15)
        )
        top = MonthTop(NOVEMBER, tuple(
            board(game_id, title, (('attempts', long_names), ('time', long_names)))
            for game_id, title in (('ladder', 'Лесенка'), ('salad', 'Салатик'),
                                   ('censorly', 'Цензурка'), ('alphabetty', 'Алфавитка'))
        ))
        self.assertLessEqual(month_top._visible_length(build_caption(top)), 1024)

    def test_card_declines_release_and_player_counts(self):
        for releases, players, phrase in (
            (30, 812, 'Решили все 30 лесенок: <b>20</b> из 812 игроков'),
            (31, 21, 'Решили все 31 лесенку: <b>20</b> из 21 игрока'),
            (28, 3, 'Решили все 28 лесенок: <b>20</b> из 3 игроков'),
        ):
            top = MonthTop(NOVEMBER, (board(
                'ladder', 'Лесенка', (('time', (row('a'),)),), releases=releases, players=players,
            ),))
            self.assertIn(phrase, card_html(build_cards(top)[0]))

    def test_two_lists_for_attempt_games(self):
        cards = build_cards(sample_top())
        self.assertEqual([len(card.lists) for card in cards], [1, 1, 2])
        self.assertEqual(cards[2].lists[0].heading, 'Меньше всего попыток')


@override_settings(TELEGRAM_BOT_TOKEN='t', TELEGRAM_ADMIN_CHAT_ID='1')
class MonthTopTickTests(TestCase):
    def setUp(self):
        project, _ = Project.objects.get_or_create(pk='sections')
        if not Game.objects.filter(pk='ladder').exists():
            Game.objects.create(id='ladder', name='Лесенка', project=project)

    def msk(self, *args):
        return datetime(*args, tzinfo=MOSCOW)

    @patch.object(month_top, 'send_admin_preview', return_value=(True, 'ok'))
    def test_notice_goes_once_on_the_last_evening(self, preview):
        process_month_top_tick(self.msk(2026, 11, 30, 18, 0))
        process_month_top_tick(self.msk(2026, 11, 30, 18, 1))
        preview.assert_called_once_with(NOVEMBER, notice=True)

    @patch.object(month_top, 'send_admin_preview', return_value=(True, 'ok'))
    def test_no_notice_on_other_days_or_hours(self, preview):
        process_month_top_tick(self.msk(2026, 11, 29, 18, 0))
        process_month_top_tick(self.msk(2026, 11, 30, 17, 59))
        preview.assert_not_called()

    @patch.object(month_top, 'send_admin_preview', return_value=(False, 'boom'))
    def test_failed_notice_is_retried(self, preview):
        process_month_top_tick(self.msk(2026, 11, 30, 18, 0))
        process_month_top_tick(self.msk(2026, 11, 30, 18, 1))
        self.assertEqual(preview.call_count, 2)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    @patch.object(month_top, 'send_admin_preview', side_effect=FileNotFoundError('no <font>'))
    def test_lasting_notice_failure_is_reported_once(self, _preview, admin):
        process_month_top_tick(self.msk(2026, 11, 30, 18, 0))
        admin.assert_not_called()
        process_month_top_tick(self.msk(2026, 11, 30, 18, 5))
        process_month_top_tick(self.msk(2026, 11, 30, 18, 6))
        self.assertEqual(admin.call_count, 1)
        self.assertIn('no &lt;font&gt;', admin.call_args.args[0])

    @patch('games.ops.telegram.channels.daily_post.channel_ready', return_value=True)
    @patch.object(month_top, 'schedule_month_top')
    @patch.object(month_top, 'build_month_top', side_effect=lambda month: sample_top())
    def test_schedules_once_on_the_first(self, _build, schedule, _ready):
        process_month_top_tick(self.msk(2026, 12, 1, 12, 0))
        process_month_top_tick(self.msk(2026, 12, 1, 12, 1))
        schedule.assert_called_once()
        self.assertEqual(schedule.call_args.args[0], NOVEMBER)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    @patch('games.ops.telegram.channels.daily_post.channel_ready', return_value=True)
    @patch.object(month_top, 'schedule_month_top')
    @patch.object(month_top, 'build_month_top')
    def test_cancel_skips_the_post(self, build, schedule, _ready, admin):
        month_top.set_cancelled(NOVEMBER, True)
        process_month_top_tick(self.msk(2026, 12, 1, 12, 0))
        process_month_top_tick(self.msk(2026, 12, 1, 12, 1))
        schedule.assert_not_called()
        build.assert_not_called()
        self.assertEqual(admin.call_count, 1)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    @patch('games.ops.telegram.channels.daily_post.channel_ready', return_value=True)
    @patch.object(month_top, 'schedule_month_top')
    @patch.object(month_top, 'build_month_top')
    def test_waits_for_tables_then_tells_admin(self, build, schedule, _ready, admin):
        top = sample_top()
        build.return_value = MonthTop(top.month, top.boards[:1] + (board('salad', 'Салатик', (), ready=False),))
        process_month_top_tick(self.msk(2026, 12, 1, 12, 10))
        admin.assert_not_called()
        process_month_top_tick(self.msk(2026, 12, 1, 12, 55))
        process_month_top_tick(self.msk(2026, 12, 1, 12, 56))
        schedule.assert_not_called()
        self.assertEqual(admin.call_count, 1)

    @patch('games.ops.telegram.transport.api.answer_callback_query')
    @patch('games.ops.telegram.transport.api.edit_message_reply_markup')
    def test_button_toggles_cancel(self, edit, answer):
        from games.ops.telegram.bot.callbacks import handle_callback_query

        handle_callback_query({'id': 'c', 'data': 'monthtop:cancel:202611',
                               'message': {'chat': {'id': 1}, 'message_id': 5}})
        self.assertTrue(month_top.is_cancelled(NOVEMBER))
        self.assertIn('resume', edit.call_args.args[2]['inline_keyboard'][0][0]['callback_data'])
        handle_callback_query({'id': 'c', 'data': 'monthtop:resume:202611',
                               'message': {'chat': {'id': 1}, 'message_id': 5}})
        self.assertFalse(month_top.is_cancelled(NOVEMBER))

    @patch('games.ops.telegram.transport.api.answer_callback_query')
    @patch('games.ops.telegram.transport.api.edit_message_reply_markup')
    def test_button_after_scheduling_only_explains(self, edit, answer):
        TelegramGameAnnouncement.objects.create(game_id='ladder', kind='month_top_posted:2026-11')
        month_top.handle_month_top_callback('cancel', 202611, 'c', 1, 5)
        self.assertFalse(month_top.is_cancelled(NOVEMBER))
        edit.assert_not_called()
        self.assertTrue(answer.call_args.kwargs.get('show_alert'))


class CrypticMonthTopTests(TestCase):
    def test_cryptic_has_a_card_style(self):
        from games.daily.registry import get_daily_game

        self.assertTrue(get_daily_game('cryptic').capabilities.aggregate_results)
        self.assertIn('cryptic', month_top.GAME_STYLES)
        top = MonthTop(NOVEMBER, (
            board('cryptic', 'Криптик', (('time', (row('Ольга', '0:45'),)),), perfect=3, releases=21),
        ))
        cards = build_cards(top)
        self.assertEqual(len(cards), 1)
        self.assertIn('Решили все 21 криптик', card_html(cards[0]))


class HuntMonthTopTests(TestCase):
    def _build(self, month):
        from games.models import Game, Project

        project, _ = Project.objects.get_or_create(id='sections')
        for game_id in ('ladder', 'advent'):
            Game.objects.update_or_create(
                id=game_id, defaults={'name': game_id, 'author': 'test', 'project': project},
            )

        def read(game, definition, asked):
            hunt = definition.game_id == 'advent'
            played = not hunt or asked.month == 12
            return board(
                definition.game_id, definition.title,
                (('time', (row('Ольга', '1:30'), row('Пётр', ''))),) if played else (),
                releases=25 if played else 0,
            )

        with patch.object(month_top, '_read_board', side_effect=read):
            return month_top.build_month_top(month)

    def test_hunt_closes_the_december_post(self):
        top = self._build(date(2026, 12, 1))
        self.assertEqual(top.boards[-1].game_id, 'advent')
        page = card_html(build_cards(top)[-1])
        self.assertIn('Решили все 25 заданий', page)
        self.assertIn('<div class="val">—</div>', page)
        caption = build_caption(top)
        self.assertIn('🎄 New Year Hunt: быстрее всех Ольга (1:30)', caption)
        self.assertIn('>New Year Hunt</a>', caption)
        self.assertIn('>лесенка</a>', caption)

    def test_hunt_is_absent_from_other_months(self):
        top = self._build(date(2027, 1, 1))
        self.assertNotIn('advent', [item.game_id for item in top.boards])
