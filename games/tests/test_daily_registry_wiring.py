"""Each daily game in the registry is wired into every subsystem, or says why not.

Adding a game to ``DAILY_GAME_REGISTRY`` is the one place to start: the home
page card, reminders, statistics, the 22:00 review, admin reports and /support
links read the registry. Its fields say the rest (``channel_post_key``,
``support_path``, ``capabilities``). The lists below still live elsewhere, so
this test names what is left to set up for a new game.
"""

from django.test import SimpleTestCase

from games.daily.registry import DAILY_GAME_REGISTRY


def _hub_meta():
    from games.sections.hub import SECTION_HUB_META

    return {game_id for game_id, meta in SECTION_HUB_META.items() if meta.get('icon')}


def _top_nav():
    from games.sections.hub import DAILY_NAV_SECTION_IDS

    return set(DAILY_NAV_SECTION_IDS)


def _reminder_prompt():
    from games.templatetags.notification_tags import PROMPT_WORDS

    return set(PROMPT_WORDS)


def _channel_posts():
    from games.ops.telegram.channels.daily_post import CHANNEL_TICK_ORDER

    return set(CHANNEL_TICK_ORDER)


SUBSYSTEMS = {
    'иконка и тексты раздела (sections.hub.SECTION_HUB_META)': _hub_meta,
    'верхнее меню (sections.hub.DAILY_NAV_SECTION_IDS)': _top_nav,
    'предложение напоминания (templatetags.notification_tags.PROMPT_WORDS)': _reminder_prompt,
    'пост в канале (channel_post_key, channels/<key>.py, CHANNEL_TICK_ORDER)': _channel_posts,
}

# (game id, subsystem) left out on purpose, with the reason.
NOT_WIRED = {
    ('alphabetty', 'пост в канале (channel_post_key, channels/<key>.py, CHANNEL_TICK_ORDER)'):
        'постера Алфавитки нет; напоминание «как в канале» — 12:30',
    ('cryptic', 'пост в канале (channel_post_key, channels/<key>.py, CHANNEL_TICK_ORDER)'):
        'постера Криптиков пока нет',
    ('cryptic', 'верхнее меню (sections.hub.DAILY_NAV_SECTION_IDS)'):
        'пока не показываем в меню (решение от 2026-12-02)',
}


class DailyRegistryWiringTests(SimpleTestCase):
    def test_every_daily_game_is_wired_or_excused(self):
        missing = []
        for name, wired_ids in SUBSYSTEMS.items():
            wired = wired_ids()
            for definition in DAILY_GAME_REGISTRY.all():
                key = (definition.game_id, name)
                if definition.game_id not in wired and key not in NOT_WIRED:
                    missing.append('{}: {}'.format(definition.game_id, name))
        self.assertEqual(
            missing, [],
            'Не настроено (настройте или добавьте в NOT_WIRED с причиной):\n' + '\n'.join(missing),
        )

    def test_excuses_are_current(self):
        stale = []
        for (game_id, name), _reason in NOT_WIRED.items():
            if DAILY_GAME_REGISTRY.get(game_id) is None or name not in SUBSYSTEMS:
                stale.append('{}: {}'.format(game_id, name))
            elif game_id in SUBSYSTEMS[name]():
                stale.append('{}: {} (уже настроено)'.format(game_id, name))
        self.assertEqual(stale, [])
