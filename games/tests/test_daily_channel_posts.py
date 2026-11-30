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
