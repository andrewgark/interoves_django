from datetime import date, datetime, timezone
from types import SimpleNamespace

from django.http import QueryDict
from django.test import SimpleTestCase

from games.daily.page.archive import (
    archive_query_string,
    build_daily_archive_context,
    build_daily_archive_items,
)


class DailyArchiveContextTests(SimpleTestCase):
    def test_archive_query_string_keeps_repeated_values_and_omits_month(self):
        query = QueryDict('month=2026-05&tag=one&tag=two&play_mode=team')

        self.assertEqual(
            archive_query_string(query),
            'tag=one&tag=two&play_mode=team',
        )

    def test_archive_items_share_one_neutral_shape(self):
        links = [SimpleNamespace(number=12), SimpleNamespace(number=13)]
        published = {
            12: datetime(2026, 5, 9, 12, tzinfo=timezone.utc),
            13: None,
        }

        items = build_daily_archive_items(
            links,
            game_id='demo',
            publish_at_for_number=published.get,
            href_for_number=lambda number: '/demo/{}/'.format(number),
            timezone_name=timezone.utc,
        )

        self.assertEqual(items, [{
            'date': date(2026, 5, 9),
            'key': '12',
            'number': 12,
            'anchor': 'demo-12',
            'href': '/demo/12/',
        }])

    def items(self):
        return [
            {'date': date(2026, 3, 31), 'key': '1', 'number': 1, 'anchor': 'ladder-1', 'href': '/ladder/1/'},
            {'date': date(2026, 5, 2), 'key': '2', 'number': 2, 'anchor': 'ladder-2', 'href': '/ladder/2/'},
            {'date': date(2026, 5, 20), 'key': '3', 'number': 3, 'anchor': 'ladder-3', 'href': '/ladder/3/'},
        ]

    def test_days_after_the_last_day_are_marked(self):
        items = [
            {'date': date(2026, 12, day), 'key': str(day), 'number': day, 'anchor': 'advent-{}'.format(day),
             'href': '/advent/{}/'.format(day)}
            for day in range(1, 9)
        ]
        context = build_daily_archive_context(
            items=items, today=date(2026, 12, 8), archive_url='/advent/',
            end_date=date(2026, 12, 25), lang='en',
        )
        days = {
            cell['number']: cell for week in context['daily_archive_weeks'] for cell in week
            if cell['is_current_month']
        }
        self.assertFalse(days[8]['is_after_end'])
        self.assertFalse(days[25]['is_after_end'])
        self.assertTrue(all(days[day]['is_after_end'] for day in range(26, 32)))
        self.assertEqual(context['daily_archive_after_end_hint'], 'No puzzles after December 25')

    def test_default_month_prefers_current_month_then_latest(self):
        context = build_daily_archive_context(items=self.items(), today=date(2026, 5, 9), archive_url='/ladder/')
        self.assertEqual(context['daily_archive_month'], '2026-05')
        self.assertEqual(context['daily_archive_archive_label'], 'мая 2026')
        self.assertEqual(context['daily_archive_previous']['href'], '/ladder/?month=2026-03')
        self.assertEqual(context['daily_archive_previous']['month_label'], 'Март 2026')
        self.assertIsNone(context['daily_archive_next'])

        context = build_daily_archive_context(items=self.items(), today=date(2026, 7, 9), archive_url='/ladder/')
        self.assertEqual(context['daily_archive_month'], '2026-05')

    def test_invalid_month_falls_back_and_missing_months_are_skipped(self):
        context = build_daily_archive_context(items=self.items(), requested_month='not-a-month', today=date(2026, 5, 9), archive_url='/ladder/')
        self.assertEqual([m['key'] for m in context['daily_archive_months']], ['2026-03', '2026-05'])

    def test_states_and_anchors_are_game_neutral(self):
        context = build_daily_archive_context(items=self.items(), requested_month='2026-05', today=date(2026, 5, 2), completed_keys={'2'}, archive_url='/ladder/', game_label='Лесенка')
        cells = [cell for week in context['daily_archive_weeks'] for cell in week if cell['date'].month == 5]
        available = {cell['date'].day: cell for cell in cells}
        self.assertTrue(available[2]['is_today'])
        self.assertTrue(available[2]['is_completed'])
        self.assertEqual(available[2]['href'], '/ladder/2/')
        self.assertIn('Лесенка №2', available[2]['aria_label'])
        self.assertFalse(available[3]['is_available'])
        self.assertIn('задания нет', next(cell for cell in cells if cell['date'].day == 3)['aria_label'])

    def test_archive_statuses_are_carried_to_calendar_days(self):
        context = build_daily_archive_context(
            items=self.items(), requested_month='2026-05', archive_url='/ladder/',
            completed_keys={'3'}, status_by_key={'2': 'partial', '3': 'solved'},
        )
        cells = [cell for week in context['daily_archive_weeks'] for cell in week]
        statuses = {
            cell['date'].day: cell['archive_status']
            for cell in cells if cell['archive_status']
        }
        self.assertEqual(statuses, {2: 'partial', 20: 'solved'})

    def test_locked_days_open_their_own_page_behind_the_paywall(self):
        context = build_daily_archive_context(
            items=self.items(), requested_month='2026-05', archive_url='/ladder/',
            locked_keys={'2'}, subscription_url='/subscription/',
        )
        cells = [cell for week in context['daily_archive_weeks'] for cell in week]
        by_day = {cell['date'].day: cell for cell in cells if cell['date'].month == 5}
        self.assertTrue(by_day[2]['is_locked'])
        # The edition page shows the Club paywall (games.club.access.archive).
        self.assertEqual(by_day[2]['href'], '/ladder/2/')
        self.assertFalse(by_day[20]['is_locked'])
        self.assertEqual(by_day[20]['href'], '/ladder/3/')

    def test_month_urls_preserve_extra_query_parameters(self):
        context = build_daily_archive_context(
            items=self.items(), requested_month='2026-05', archive_url='/ladder/',
            archive_query='play_mode=team&tag=x',
        )
        self.assertEqual(
            context['daily_archive_next'], None,
        )
        self.assertEqual(
            context['daily_archive_previous']['href'],
            '/ladder/?month=2026-03&play_mode=team&tag=x',
        )


class RememberedArchiveMonthTests(SimpleTestCase):
    """The hub keeps the month the player is working through, within one calendar month."""

    items = DailyArchiveContextTests.items

    def context_for(self, path, *, today, cookies=None):
        from unittest import mock

        from django.test import RequestFactory

        from games.daily.page import archive

        request = RequestFactory().get(path)
        request.COOKIES.update(cookies or {})
        with mock.patch.object(archive.timezone, 'localdate', return_value=today):
            return archive.refresh_daily_archive_context(
                request, items=self.items(), game_label='Салатик', game_id='salad',
            )

    def test_explicit_past_month_is_remembered_with_the_current_month(self):
        context = self.context_for('/salad/?month=2026-03', today=date(2026, 5, 9))
        self.assertEqual(context['daily_archive_month'], '2026-03')
        self.assertEqual(context['daily_archive_remember_cookie'], 'daily_archive_month_salad')
        self.assertEqual(context['daily_archive_remember_value'], '2026-03@2026-05')

    def test_remembered_month_is_used_without_query(self):
        context = self.context_for(
            '/salad/', today=date(2026, 5, 20),
            cookies={'daily_archive_month_salad': '2026-03@2026-05'},
        )
        self.assertEqual(context['daily_archive_month'], '2026-03')
        self.assertEqual(context['daily_archive_remember_value'], '2026-03@2026-05')

    def test_remembered_month_written_by_the_browser_is_url_encoded(self):
        # daily_archive.js stores the value with encodeURIComponent.
        context = self.context_for(
            '/salad/', today=date(2026, 5, 20),
            cookies={'daily_archive_month_salad': '2026-03%402026-05'},
        )
        self.assertEqual(context['daily_archive_month'], '2026-03')

    def test_remembered_month_is_dropped_once_a_new_month_starts(self):
        context = self.context_for(
            '/salad/', today=date(2026, 6, 1),
            cookies={'daily_archive_month_salad': '2026-03@2026-05'},
        )
        self.assertEqual(context['daily_archive_month'], '2026-05')
        self.assertEqual(context['daily_archive_remember_value'], '')

    def test_choosing_the_current_month_forgets_the_remembered_one(self):
        context = self.context_for(
            '/salad/?month=2026-05', today=date(2026, 5, 9),
            cookies={'daily_archive_month_salad': '2026-03@2026-05'},
        )
        self.assertEqual(context['daily_archive_month'], '2026-05')
        self.assertEqual(context['daily_archive_remember_value'], '')

    def test_other_games_do_not_share_the_remembered_month(self):
        from unittest import mock

        from django.test import RequestFactory

        from games.daily.page import archive

        request = RequestFactory().get('/ladder/')
        request.COOKIES['daily_archive_month_salad'] = '2026-03@2026-05'
        with mock.patch.object(archive.timezone, 'localdate', return_value=date(2026, 5, 9)):
            context = archive.refresh_daily_archive_context(
                request, items=self.items(), game_label='Лесенка', game_id='ladder',
            )
        self.assertEqual(context['daily_archive_month'], '2026-05')


class HubCardPathTests(SimpleTestCase):
    def test_numbered_puzzle_links_to_its_card(self):
        from games.sections.paths import section_hub_card_path

        self.assertEqual(section_hub_card_path('ladder', '24'), '/ladder/#ladder-24')
        self.assertEqual(section_hub_card_path('censorly', 7), '/censorly/#censorly-7')

    def test_share_hash_or_missing_number_links_to_the_plain_hub(self):
        from games.sections.paths import section_hub_card_path

        self.assertEqual(section_hub_card_path('salad', 'a1b2c3'), '/salad/')
        self.assertEqual(section_hub_card_path('salad', None), '/salad/')
