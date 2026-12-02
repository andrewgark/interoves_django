"""Blank production secrets and trackers that test settings would otherwise inherit.

Covers Telegram and the social networks (X, Instagram, Threads).

settings.py loads the real Telegram bot token and admin chat id from
secrets/, so any test that triggers a notifier without mocking it would post
into the real admin chat.  Tests that exercise Telegram set their own fake
values via override_settings and mock the HTTP layer.
"""

TELEGRAM_BOT_TOKEN = ''
TELEGRAM_ADMIN_CHAT_ID = ''
TELEGRAM_NOTIFY_CHAT_ID = ''
TELEGRAM_ANNOUNCE_CHAT_IDS = []
TELEGRAM_CHANNEL_CHAT_ID = ''
TELEGRAM_WEBHOOK_SECRET = ''
TELEGRAM_API_ID = 0
TELEGRAM_API_HASH = ''
TELEGRAM_USER_SESSION = ''

# The same for the social networks: with real tokens from secrets/, a test that
# queues a post without mocking the network published to the real Threads API.
TWITTER_API_KEY = ''
TWITTER_API_SECRET = ''
TWITTER_ACCESS_TOKEN = ''
TWITTER_ACCESS_TOKEN_SECRET = ''
INSTAGRAM_APP_SECRET = ''
INSTAGRAM_ACCESS_TOKEN = ''
THREADS_ACCESS_TOKEN = ''

# Browser tests must not send hits to the real Yandex Metrika counter.
# Counter 0 keeps the ym() stub and analytics helper but loads no tag.js.
YANDEX_METRIKA_COUNTER_ID = 0
