"""Header nav context: the same header on every page, built lazily."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from games.site.http.context import (
    feedback_nav,
    friends_nav,
    notifications_nav,
    ui_section_games,
)

KEY = '12f0b5f2a9c678b6'


def _request(path):
    request = RequestFactory().get(path)
    request.user = SimpleNamespace(is_authenticated=False)
    request.resolver_match = resolve(path)
    return request


class SitePageRoutesTests(SimpleTestCase):
    """Player pages carry a ui_/new_ route name.

    Notifications are marked read by route name, and error alerts and logs
    name the route. Unnamed routes once also hid the menu and the bell.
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
                self.assertRegex(resolve(path).url_name or '', r'^(ui|new)_')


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


class HeaderBadgesTests(SimpleTestCase):
    """The bell and profile badges show on every page with the site header."""

    def _member_request(self, path):
        request = _request(path)
        request.user = SimpleNamespace(is_authenticated=True, pk=7)
        return request

    def test_public_page_gets_the_bell_and_badges(self):
        request = self._member_request('/about/')
        with patch('games.notifications.service.badge_count', return_value=3), \
                patch('games.community.friends.incoming_count', return_value=1), \
                patch('games.site.pages.profile.feedback.user_has_unread_feedback', return_value=True):
            bell = notifications_nav(request)
            self.assertTrue(bell['notifications_enabled'])
            self.assertEqual(bell['notifications_badge'], 3)
            self.assertEqual(friends_nav(request)['friend_requests_count'], 1)
            self.assertTrue(feedback_nav(request)['has_unread_feedback'])

    def test_badges_are_counted_only_when_the_header_renders(self):
        request = self._member_request('/about/')
        with patch('games.notifications.service.badge_count', return_value=0) as badge, \
                patch('games.community.friends.incoming_count', return_value=0) as friends:
            notifications_nav(request)
            friends_nav(request)
            badge.assert_not_called()
            friends.assert_not_called()

    def test_a_failing_count_shows_no_badge(self):
        request = self._member_request('/about/')
        with patch('games.notifications.service.badge_count', side_effect=RuntimeError), \
                self.assertLogs('application', 'ERROR'):
            self.assertFalse(notifications_nav(request)['notifications_badge'])

    def test_anonymous_visitor_gets_no_bell(self):
        request = _request('/about/')
        self.assertEqual(notifications_nav(request), {})
        self.assertFalse(friends_nav(request)['friend_requests_count'])
