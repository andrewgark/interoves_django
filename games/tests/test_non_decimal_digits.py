"""«²» passes str.isdigit() but int() rejects it: bad input must not be a 500."""
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from games.club.next_game import VotePayloadError, _parse_amount_minor
from games.console.people.search import search
from games.daily.timing.session import _int_or
from games.gameplay.letter_hints import is_letter_number
from games.models import Game
from games.results.standings.aggregate_leaderboard import _choose_window
from games.site.http import site_version


class NonDecimalDigitTests(SimpleTestCase):
    def test_site_version_cookie(self):
        version = next(iter(site_version.VERSIONS))
        request = SimpleNamespace(COOKIES={site_version.COOKIE_NAME: 'chosen:{}:²'.format(version)})
        self.assertIsNone(site_version.saved_decision(request))

    def test_vote_amount(self):
        with self.assertRaises(VotePayloadError):
            _parse_amount_minor('²')
        self.assertEqual(_parse_amount_minor('500'), 500)

    def test_timer_numbers(self):
        for raw in ('²', '--5', '', 'abc', None):
            with self.subTest(raw=raw):
                self.assertIsNone(_int_or(raw, None))
        self.assertEqual(_int_or('-5', None), -5)
        self.assertEqual(_int_or(7, None), 7)

    def test_letter_number(self):
        self.assertFalse(is_letter_number('²'))


class NonDecimalQueryTests(TestCase):
    def test_console_search(self):
        for query in ('²', 'user:²', 'task:²', 'attempt:²'):
            with self.subTest(query=query):
                self.assertEqual(list(search(query)), [])

    def test_junk_anchor_falls_back(self):
        game = Game.objects.get(pk='salad')
        for anchor in ('²', 'w:²', '9' * 5000):
            with self.subTest(anchor=anchor[:5]):
                window, _older, _newer = _choose_window(game, limit=10, anchor=anchor)
                self.assertIsNotNone(window)
