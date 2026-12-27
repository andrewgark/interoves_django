"""Daily advent puzzle hunt channel post, in English, through SocialQueuePost.

Prepared at 00:15 MSK with the other daily posts; Telegram delivers it at
13:30 Yerevan time (12:30 MSK). Telegram only: the hunt is not announced on
the other networks.
"""

from __future__ import annotations

import re
from datetime import datetime

from games.daily.catalog.advent import ADVENT_GAME_ID
from games.models import GameTaskGroup
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels.single_answer import (
    SingleAnswerEdition,
    escape,
    register_single_answer_post,
    resolve_by_number,
    resolve_today,
)
from games.sections.hub import section_icon

# 13:30 in Yerevan (UTC+4) is 12:30 in Moscow (UTC+3).
PUBLISH_HOUR = 12
PUBLISH_MINUTE = 30
# A long puzzle is cut to a teaser, not posted as a scroll.
TEASER_MAX_HEIGHT_PX = 1300

_DAY_PREFIX_RE = re.compile(r'^\s*day\s*\d+\s*[:.\-–—]\s*', re.I)

TodayAdvent = SingleAnswerEdition


def puzzle_title(link: GameTaskGroup) -> str:
    """«Day 6: Rainbow (META)» → «Rainbow (META)»."""
    name = str(link.name or '').strip()
    return _DAY_PREFIX_RE.sub('', name).strip() or name


def resolve_advent_by_number(number: int, now: datetime | None = None) -> SingleAnswerEdition | None:
    return resolve_by_number(ADVENT_GAME_ID, number, now)


def resolve_today_advent(now: datetime | None = None) -> SingleAnswerEdition | None:
    """The day that came out today (MSK); none after the last day."""
    return resolve_today(ADVENT_GAME_ID, now)


def build_caption(edition: SingleAnswerEdition) -> str:
    return '\n'.join((
        '{} <b>Advent Puzzle Hunt, Day {}</b>'.format(section_icon(ADVENT_GAME_ID), edition.number),
        '',
        '<b>{}</b>'.format(escape(puzzle_title(edition.link))),
        '',
        edition.play_url,
    ))


def render_advent_teaser_png(edition: SingleAnswerEdition) -> bytes:
    from games.ops.telegram.images.ladder import screenshot_page_element_png

    return screenshot_page_element_png(
        edition.screenshot_url,
        ('.new-taskcard__text',),
        viewport_width=900,
        extra_css='''
          .new-taskcard__text {{
            max-height: {}px !important;
            overflow: hidden !important;
          }}
        '''.format(TEASER_MAX_HEIGHT_PX),
        require_selector='.new-taskcard__text',
    )


ADVENT_POSTER = register_single_answer_post(
    game_id=ADVENT_GAME_ID,
    source=SocialQueuePost.SOURCE_ADVENT,
    publish_hour=PUBLISH_HOUR,
    publish_minute=PUBLISH_MINUTE,
    build_caption=build_caption,
    render=lambda edition: render_advent_teaser_png(edition),
    edition_label='Адвент, день {}',
    edition_log_label='advent day {}',
    scheduled_when='в отложенные на 13:30 по Еревану (12:30 МСК)',
    missing_today_message='Сегодня нового дня адвента нет',
    other_networks=False,
    resolve_today_fn=resolve_today_advent,
)
ADVENT_CHANNEL_POST = ADVENT_POSTER.spec
publish_at_for_date = ADVENT_POSTER.publish_at_for_date


def preview_advent_to_admin(*, now: datetime | None = None, number: int | None = None) -> tuple[bool, str]:
    """Send the advent post (picture and caption) to the admin bot chat only."""
    return ADVENT_POSTER.preview_to_admin(now=now, number=number)


def schedule_advent_channel_post(*, now=None, force=False, immediate=False, notify_admin=True):
    """Render today's day, schedule Telegram for 13:30 Yerevan."""
    return ADVENT_POSTER.schedule(now=now, force=force, immediate=immediate, notify_admin=notify_admin)
