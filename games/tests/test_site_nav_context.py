"""Header nav context: which routes count as site pages, and the lazy menu."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from games.site.http.context import site_page_url_name, ui_section_games

KEY = '12f0b5f2a9c678b6'


def _request(path):
    request = RequestFactory().get(path)
    request.user = SimpleNamespace(is_authenticated=False)
    request.resolver_match = resolve(path)
    return request


class SitePageRoutesTests(SimpleTestCase):
    """Player pages need a ui_/new_ route name, or the bell and badges vanish.

    Unnamed routes once left /cryptic/<key>/ with «Десяточки» alone in the
    menu and every per-edition results page without the bell.
    """

    def test_player_pages_have_site_route_names(self):
        paths = ['/', '/games/', '/profile/', '/ladder/results/']
        for game_id in ('ladder', 'salad', 'alphabetty', 'censorly'):
            paths += [f'/{game_id}/', f'/{game_id}/5/', f'/{game_id}/5/results/']
        for game_id in ('advent', 'cryptic', 'walls', 'palindromes', 'replacements', 'week_task'):
            paths += [
                f'/{game_id}/', f'/{game_id}/5/', f'/{game_id}/results/',
                f'/{game_id}/5/results/', f'/{game_id}/last/',
            ]
        for game_id in ('advent', 'cryptic', 'week_task'):
            paths += [f'/{game_id}/{KEY}/', f'/{game_id}/{KEY}/results/']
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(site_page_url_name(_request(path)))


class SectionMenuContextTests(SimpleTestCase):
    def test_menu_is_built_only_when_the_page_reads_it(self):
        items = [{'id': 'cryptic', 'url': '/cryptic/', 'ph_icon': '', 'title': 'Cryptic'}]
        with patch('games.sections.hub.daily_nav_items', return_value=items) as daily, \
                patch('games.site.views.pages.ui.get_section_games', return_value=[]) as sections:
            context = ui_section_games(_request(f'/cryptic/{KEY}/'))
            daily.assert_not_called()
            sections.assert_not_called()
            self.assertEqual(list(context['daily_nav_sections']), items)
            self.assertEqual(list(context['section_games']), [])

    def test_menu_does_not_depend_on_the_route_name(self):
        request = RequestFactory().get('/anything/')
        request.user = SimpleNamespace(is_authenticated=False)
        request.resolver_match = None
        with patch('games.sections.hub.daily_nav_items', return_value=[]):
            context = ui_section_games(request)
            self.assertEqual(list(context['daily_nav_sections']), [])
        self.assertFalse(context['nav_desyatochki_active'])
