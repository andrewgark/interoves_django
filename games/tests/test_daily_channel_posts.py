"""The daily channel poster registers ladder, salad, censorly and the advent, not alphabetty."""

from django.test import SimpleTestCase

from games.daily.registry import get_daily_game
from games.ops.telegram.channels.daily_post import (
    CHANNEL_TICK_ORDER,
    SECTION_CHANNEL_POSTS,
    iter_channel_posts,
)


class DailyChannelPostRegistryTests(SimpleTestCase):
    def test_tick_order_matches_registry_keys_and_skips_alphabetty(self):
        posts = iter_channel_posts()
        self.assertEqual(tuple(post.key for post in posts), CHANNEL_TICK_ORDER)
        registry_keys = tuple(key for key in CHANNEL_TICK_ORDER if key not in SECTION_CHANNEL_POSTS)
        self.assertEqual(
            tuple(get_daily_game(key).channel_post_key for key in registry_keys),
            registry_keys,
        )
        self.assertEqual(SECTION_CHANNEL_POSTS, ('advent',))
        self.assertIsNone(get_daily_game('alphabetty').channel_post_key)


class CensorlyTeaserTitleTests(SimpleTestCase):
    def test_title_mask_keeps_open_words_and_endings(self):
        from unittest import mock

        from games.ops.telegram.channels.censorly import teaser_title_for_task

        payload = {'title_tokens': [
            {'id': 0, 'kind': 'content', 'surface': 'Битва', 'lemma': 'битва',
             'length': 5, 'ending': 'а', 'stem_length': 4, 'initially_open': False},
            {'id': 1, 'kind': 'space', 'surface': ' '},
            {'id': 2, 'kind': 'stop', 'surface': 'за'},
            {'id': 3, 'kind': 'space', 'surface': ' '},
            {'id': 4, 'kind': 'content', 'surface': 'Москву', 'lemma': 'москва',
             'length': 6, 'ending': 'у', 'stem_length': 5, 'initially_open': False},
            {'id': 5, 'kind': 'punct', 'surface': ','},
            {'id': 6, 'kind': 'space', 'surface': ' '},
            {'id': 7, 'kind': 'content', 'surface': '1941', 'lemma': '1941',
             'length': 4, 'initially_open': True},
        ]}
        with mock.patch('games.puzzles.censorly.play.puzzle_from_task', return_value=payload):
            self.assertEqual(teaser_title_for_task(object()), '████а за █████у, 1941')
