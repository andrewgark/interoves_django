from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from games.daily.catalog.ladder import LADDER_PUBLISH_START_TAG
from games.sections.hub import (
    HUB_FROM_DESYATOCHKI_SECTION_IDS,
    create_game_link_context,
    daily_nav_items,
    get_desyatochki_hub_context,
    get_ladder_section_hub_card,
    get_training_section_hub_context,
)


class DailyNavigationOrderTests(SimpleTestCase):
    def test_matches_homepage_daily_card_order(self):
        # Advent joins the nav only from its first day; without its game row
        # it stays out (test_advent covers the dated cases).
        with patch('games.site.pages.hub.link_cache.cached', return_value={}):
            ids = [item['id'] for item in daily_nav_items()]
        self.assertEqual(ids, ['ladder', 'salad', 'censorly', 'alphabetty'])

    def test_icons_are_captioned_with_the_singular_name(self):
        with patch('games.site.pages.hub.link_cache.cached', return_value={}):
            captions = {item['id']: item['caption'] for item in daily_nav_items()}
        self.assertEqual(captions, {
            'ladder': 'Лесенка', 'salad': 'Салатик', 'censorly': 'Цензурка', 'alphabetty': 'Алфавитка',
        })

    def test_long_names_get_a_short_caption(self):
        # «New Year Hunt» does not fit under an icon.
        game = SimpleNamespace(id='advent')
        with patch('games.site.pages.hub.link_cache.cached', return_value={'advent': game}), \
                patch('games.sections.hub.hidden_before_first_day', return_value=False), \
                patch('games.sections.hub._nav_waits_for_first', return_value=False):
            items = {item['id']: item for item in daily_nav_items()}
        self.assertEqual(items['advent']['title'], 'New Year Hunt')
        self.assertEqual(items['advent']['caption'], 'Hunt')


class PublicDesyatochkiSectionTests(SimpleTestCase):
    def test_week_task_is_hidden_from_public_hub_and_navigation(self):
        self.assertNotIn('week_task', HUB_FROM_DESYATOCHKI_SECTION_IDS)


class _FakeGame:
    def __init__(self, game_id, links=None):
        self.id = game_id
        self.links = links or []


class _FakeLink:
    def __init__(self, number):
        self.number = str(number)


class TrainingSectionHubContextTests(SimpleTestCase):
    def test_latest_task_group(self):
        game = _FakeGame('walls', [_FakeLink(5), _FakeLink(3)])

        def fake_newest(_game):
            return game.links

        import games.sections.hub as sh
        orig = sh._newest_task_group_links
        sh._newest_task_group_links = fake_newest
        try:
            ctx = get_training_section_hub_context(game)
        finally:
            sh._newest_task_group_links = orig

        self.assertEqual(ctx['cta_number'], '5')
        self.assertEqual(ctx['cta_label'], 'Последняя стена')
        self.assertEqual(ctx['play_url'], '/walls/last/')
        self.assertFalse(ctx['is_today'])

    def test_replacements_card_is_wide(self):
        game = _FakeGame('replacements', [_FakeLink(5)])

        def fake_newest(_game):
            return game.links

        import games.sections.hub as sh
        orig = sh._newest_task_group_links
        sh._newest_task_group_links = fake_newest
        try:
            ctx = get_training_section_hub_context(game)
        finally:
            sh._newest_task_group_links = orig

        self.assertTrue(ctx['wide'])


class LadderSectionHubCardTests(SimpleTestCase):
    def _game(self, start='2026-07-08T00:00:00+03:00'):
        return type('G', (), {'id': 'ladder'})()

    def test_today_label(self):
        game = type('G', (), {'id': 'ladder', 'tags': {LADDER_PUBLISH_START_TAG: '2026-07-08T00:00:00+03:00'}})()
        now = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        card = get_ladder_section_hub_card(game, published_numbers={'1'}, now=now)
        self.assertTrue(card['is_today'])
        self.assertEqual(card['cta_label'], 'Сегодняшняя Лесенка')
        self.assertEqual(card['soon_text'], 'Новая Лесенка — каждый день.')
        self.assertFalse(card['wide'])

    def test_latest_label(self):
        game = type('G', (), {'id': 'ladder', 'tags': {LADDER_PUBLISH_START_TAG: '2026-07-08T00:00:00+03:00'}})()
        now = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        card = get_ladder_section_hub_card(game, published_numbers={'1'}, now=now)
        self.assertFalse(card['is_today'])
        self.assertEqual(card['cta_label'], 'Последняя Лесенка')


class HubSectionCardTemplateTests(SimpleTestCase):
    card = {
        'id': 'section',
        'title': 'Раздел',
        'description': 'Описание',
        'play_url': '/section/1/',
        'cta_label': 'Текущее задание',
        'is_today': True,
        'today_label': 'Сегодня',
    }

    def test_daily_card_uses_green_today_cta(self):
        html = render_to_string(
            'site/partials/hub_section_card.html',
            {'card': self.card, 'highlight_daily_cta': True},
        )

        self.assertIn('new-hub-section__cta--today', html)
        self.assertIn('new-hub-section--today', html)
        self.assertIn('new-hub-section__badge-today', html)
        self.assertNotIn('new-hub-section__cta--latest', html)

    def test_non_daily_card_uses_outline_cta_even_when_current(self):
        html = render_to_string(
            'site/partials/hub_section_card.html',
            {'card': self.card, 'highlight_daily_cta': False},
        )

        self.assertNotIn('new-hub-section__cta--today', html)
        self.assertNotIn('new-hub-section--today', html)
        self.assertNotIn('new-hub-section__badge-today', html)
        self.assertIn('new-hub-section__cta--latest', html)

    def test_streak_uses_correct_russian_day_form(self):
        for streak, word in ((1, 'день'), (2, 'дня'), (4, 'дня'), (5, 'дней'), (11, 'дней'), (21, 'день')):
            with self.subTest(streak=streak):
                html = render_to_string(
                    'site/partials/hub_section_card.html',
                    {'card': {**self.card, 'streak': streak}},
                )

                self.assertIn(f'data-tooltip="{streak} {word} подряд"', html)
                self.assertIn(f'aria-label="{streak} {word} подряд"', html)

    def test_active_streak_gets_animated_flame_and_zero_streak_is_hidden(self):
        active_html = render_to_string(
            'site/partials/hub_section_card.html',
            {'card': {**self.card, 'streak': 3}},
        )
        self.assertIn('new-hub-section__streak--active', active_html)
        self.assertIn('ph ph-fire', active_html)

        empty_html = render_to_string(
            'site/partials/hub_section_card.html',
            {'card': {**self.card, 'streak': 0}},
        )
        self.assertNotIn('new-hub-section__streak', empty_html)

    def test_daily_create_links_use_shared_metadata_and_template(self):
        for section_id, create_url in (
            ('ladder', '/create_ladder/'),
            ('salad', '/create_salad/'),
            ('alphabetty', '/create_alphabetty/'),
            ('censorly', '/create_censorly/'),
        ):
            with self.subTest(section_id=section_id):
                create_link = create_game_link_context(section_id)
                self.assertEqual(create_link['create_url'], create_url)
                self.assertTrue(create_link['create_label'])

    def test_cryptic_create_link_waits_for_the_first_edition(self):
        game = SimpleNamespace(id='cryptic', tags={'cryptic_publish_start': '2026-12-10'})
        msk = ZoneInfo('Europe/Moscow')
        before = datetime(2026, 12, 9, 23, 59, tzinfo=msk)
        after = datetime(2026, 12, 10, 0, 0, tzinfo=msk)

        self.assertIsNone(create_game_link_context('cryptic')['create_url'])
        self.assertIsNone(
            create_game_link_context('cryptic', SimpleNamespace(id='cryptic', tags={}), after)['create_url']
        )
        self.assertIsNone(create_game_link_context('cryptic', game, before)['create_url'])
        self.assertEqual(
            create_game_link_context('cryptic', game, after)['create_url'],
            '/create_cryptic/',
        )

    def test_create_link_starts_on_new_line_for_daily_games(self):
        for section_id, create_url in (
            ('ladder', '/create_ladder/'),
            ('alphabetty', '/create_alphabetty/'),
            ('salad', '/create_salad/'),
            ('censorly', '/create_censorly/'),
        ):
            with self.subTest(section_id=section_id):
                card = {
                    **self.card,
                    'id': section_id,
                    'section_url': f'/{section_id}/',
                    'all_link_label': 'Все →',
                    **create_game_link_context(section_id),
                }
                html = render_to_string(
                    'site/partials/hub_section_card.html',
                    {'card': card},
                )

                self.assertIn(f'<br><a class="new-link-dotted" href="{create_url}">', html)
                self.assertNotIn('· <a class="new-link-dotted"', html)


class DesyatochkiHubContextTests(SimpleTestCase):
    def _game(self, game_id, start_iso, end_iso=None):
        start = datetime.fromisoformat(start_iso)
        if end_iso is None:
            end = start.replace(hour=min(start.hour + 4, 23))
            if end <= start:
                end = start
        else:
            end = datetime.fromisoformat(end_iso)
        return type('G', (), {
            'id': game_id,
            'start_time': start,
            'end_time': end,
        })()

    def test_today_game(self):
        now = datetime(2026, 7, 10, 20, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [
            self._game('g2', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00'),
            self._game('g1', '2026-07-03T18:00:00+03:00', '2026-07-03T22:00:00+03:00'),
        ]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertTrue(ctx['is_today'])
        self.assertEqual(ctx['cta_label'], 'Сегодняшняя Десяточка')
        self.assertEqual(ctx['play_url'], '/games/g2/')
        self.assertEqual(ctx['announced_game'].id, 'g2')

    def test_today_game_not_started_yet_cta_points_to_latest_started(self):
        now = datetime(2026, 7, 10, 15, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [
            self._game('g2', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00'),
            self._game('g1', '2026-07-03T18:00:00+03:00', '2026-07-03T22:00:00+03:00'),
        ]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertFalse(ctx['is_today'])
        self.assertEqual(ctx['cta_label'], 'Последняя Десяточка')
        self.assertEqual(ctx['play_url'], '/games/g1/')
        self.assertEqual(ctx['announced_game'].id, 'g2')

    def test_latest_game(self):
        now = datetime(2026, 7, 10, 15, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [self._game('g1', '2026-07-03T18:00:00+03:00', '2026-07-03T22:00:00+03:00')]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertFalse(ctx['is_today'])
        self.assertEqual(ctx['cta_label'], 'Последняя Десяточка')
        self.assertIsNone(ctx['announced_game'])

    def test_announced_future_game(self):
        now = datetime(2026, 7, 10, 15, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [
            self._game('future', '2026-07-20T18:00:00+03:00', '2026-07-20T22:00:00+03:00'),
            self._game('past', '2026-07-03T18:00:00+03:00', '2026-07-03T22:00:00+03:00'),
        ]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertEqual(ctx['announced_game'].id, 'future')
        self.assertEqual(ctx['announced_games'], [ctx['announced_game']])
        self.assertEqual(ctx['play_url'], '/games/past/')
        self.assertEqual(ctx['cta_label'], 'Последняя Десяточка')
        self.assertFalse(ctx['is_today'])

    def test_started_game_still_announced(self):
        now = datetime(2026, 7, 10, 20, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [self._game('g1', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00')]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertEqual(ctx['announced_game'].id, 'g1')
        self.assertEqual(ctx['announced_games'], [ctx['announced_game']])

    def test_ended_game_announced_within_a_day(self):
        now = datetime(2026, 7, 11, 10, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [self._game('g1', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00')]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertEqual(ctx['announced_game'].id, 'g1')

    def test_ended_game_not_announced_after_a_day(self):
        now = datetime(2026, 7, 11, 23, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [self._game('g1', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00')]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertIsNone(ctx['announced_game'])
        self.assertEqual(ctx['announced_games'], [])

    def test_upcoming_preferred_over_live(self):
        now = datetime(2026, 7, 10, 20, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        games = [
            self._game('future', '2026-07-20T18:00:00+03:00', '2026-07-20T22:00:00+03:00'),
            self._game('live', '2026-07-10T18:00:00+03:00', '2026-07-10T22:00:00+03:00'),
        ]
        ctx = get_desyatochki_hub_context(games, now=now)
        self.assertEqual(ctx['announced_game'].id, 'future')


class CountLabelTests(SimpleTestCase):
    def test_russian_plural_forms(self):
        from games.daily.page.section import count_label

        cases = {1: '1 штука', 3: '3 штуки', 5: '5 штук', 11: '11 штук', 21: '21 штука', 112: '112 штук', 122: '122 штуки'}
        for n, expected in cases.items():
            self.assertEqual(count_label(n, 'salad'), expected)
