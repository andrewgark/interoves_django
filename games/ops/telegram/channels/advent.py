"""Daily advent puzzle hunt channel post, in English, through SocialQueuePost.

Prepared at 00:15 MSK with the other daily posts; Telegram delivers it at
13:30 Yerevan time (12:30 MSK). Telegram only: the hunt is not announced on
the other networks.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from django.utils import timezone

from games.daily.catalog.advent import ADVENT_GAME_ID
from games.daily.page.section import MOSCOW, current_number_for, publish_at_for
from games.models import Game, GameTaskGroup, Task
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels.daily_post import (
    ChannelPostSpec,
    deliver_admin_photo,
    publish_clock,
    register_channel_post,
    schedule_channel_post,
)
from games.ops.telegram.links import admin_url
from games.ops.telegram.transport.api import send_message, send_photo
from games.ops.telegram.transport.config import telegram_admin_configured
from games.sections.paths import section_play_path

logger = logging.getLogger('application')

PREPARE_HOUR = 0
PREPARE_MINUTE = 15
# 13:30 in Yerevan (UTC+4) is 12:30 in Moscow (UTC+3).
PUBLISH_HOUR = 12
PUBLISH_MINUTE = 30
WINDOW_MINUTES = 5
# A long puzzle is cut to a teaser, not posted as a scroll.
TEASER_MAX_HEIGHT_PX = 1300

_DAY_PREFIX_RE = re.compile(r'^\s*day\s*\d+\s*[:.\-–—]\s*', re.I)


@dataclass
class TodayAdvent:
    game: Game
    number: int
    link: GameTaskGroup
    task: Task
    play_url: str
    screenshot_url: str
    advent_date: date


def publish_at_for_date(advent_date: date) -> datetime:
    return publish_clock(advent_date, PUBLISH_HOUR, PUBLISH_MINUTE)


def puzzle_title(link: GameTaskGroup) -> str:
    """«Day 6: Rainbow (META)» → «Rainbow (META)»."""
    name = str(link.name or '').strip()
    return _DAY_PREFIX_RE.sub('', name).strip() or name


def _escape(text) -> str:
    return html.escape(str(text), quote=False)


def _screenshot_url(game: Game, link: GameTaskGroup) -> str:
    """The share-hash URL opens a day before its date, so a preview works early."""
    return admin_url(section_play_path(game.id, link.share_hash or link.number))


def resolve_advent_by_number(number: int, now: datetime | None = None) -> TodayAdvent | None:
    now = now or timezone.now()
    game = Game.objects.filter(id=ADVENT_GAME_ID).first()
    if game is None:
        return None
    link = (
        GameTaskGroup.objects.filter(game=game, number=str(number), is_deferred=False)
        .select_related('task_group').first()
    )
    if link is None or link.task_group_id is None:
        return None
    task = Task.objects.filter(task_group_id=link.task_group_id).order_by('id').first()
    if task is None:
        return None
    publish_at = publish_at_for(game, int(number))
    advent_date = (publish_at or now).astimezone(MOSCOW).date()
    return TodayAdvent(
        game=game,
        number=int(number),
        link=link,
        task=task,
        play_url=admin_url(section_play_path(game.id, number)),
        screenshot_url=_screenshot_url(game, link),
        advent_date=advent_date,
    )


def resolve_today_advent(now: datetime | None = None) -> TodayAdvent | None:
    """The day that came out today (MSK); none after the last day."""
    now = now or timezone.now()
    game = Game.objects.filter(id=ADVENT_GAME_ID).first()
    if game is None:
        return None
    number = current_number_for(game, now)
    if number is None:
        return None
    publish_at = publish_at_for(game, number)
    if publish_at is None or publish_at.astimezone(MOSCOW).date() != now.astimezone(MOSCOW).date():
        return None
    return resolve_advent_by_number(number, now)


def build_caption(edition: TodayAdvent) -> str:
    return '\n'.join((
        '🎄 <b>Advent Puzzle Hunt, Day {}</b>'.format(edition.number),
        '<b>{}</b>'.format(_escape(puzzle_title(edition.link))),
        '',
        'A new puzzle every day from December 1 to 25. '
        'No instructions: find the pattern, get a word or a short phrase. '
        'Puzzles and answers are in English.',
        '',
        edition.play_url,
    ))


def render_advent_teaser_png(edition: TodayAdvent) -> bytes:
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


def _send_photo(*args, **kwargs):
    return send_photo(*args, **kwargs)


def _send_message(*args, **kwargs):
    return send_message(*args, **kwargs)


ADVENT_CHANNEL_POST = ChannelPostSpec(
    key='advent',
    source=SocialQueuePost.SOURCE_ADVENT,
    stats_key='advent_scheduled',
    prepare_hour=PREPARE_HOUR,
    prepare_minute=PREPARE_MINUTE,
    window_minutes=WINDOW_MINUTES,
    sync_task=False,
    warn_when_late=False,
    resolve_today=resolve_today_advent,
    edition_date=lambda edition: edition.advent_date,
    build_caption=build_caption,
    render=render_advent_teaser_png,
    render_failure_url=lambda edition: edition.screenshot_url,
    publish_at=publish_at_for_date,
    send_photo=_send_photo,
    send_message=_send_message,
    skip_unconfigured_message='Advent channel schedule skipped: Telegram channel is not configured',
    skip_unpublished_message='Advent channel schedule skipped: no advent day out today',
    skip_unpublished_level='debug',
    failure_label='Адвент, день {}',
    render_failure_kind='advent day {}',
    late_error=(
        '12:30 MSK already passed for {}; refusing immediate send. '
        'Use --now only for an intentional immediate post.'
    ),
    scheduled_when='в отложенные на 13:30 по Еревану (12:30 МСК)',
    admin_channel_preview='Канал @interoves: адвент, день {} — {}\n\n{}',
    image_filename='advent-{}.png',
    render_failed_log='Advent channel render failed for day %s',
    prepare_failed_log='Advent channel post preparation failed for day %s',
    notify_render_failure_log='Failed to notify admin about advent render failure',
    notify_late_log='Failed to notify admin about late advent post',
    notify_post_failure_log='Failed to notify admin about advent post failure',
    notify_telegram_failure_log='Failed to notify admin about advent Telegram failure',
    admin_preview_failed_log='Admin preview for advent channel post failed',
    tick_failure_message='Advent channel tick failed',
    missing_today_message='Сегодня нового дня адвента нет',
    preview_success='Адвент, день {number} → admin chat (message_id={message_id})',
    preview_render_failed_log='Advent admin preview render failed',
    other_networks=False,
)
register_channel_post(ADVENT_CHANNEL_POST)


def preview_advent_to_admin(
    *, now: datetime | None = None, number: int | None = None,
) -> tuple[bool, str]:
    """Send the advent post (picture and caption) to the admin bot chat only."""
    if not telegram_admin_configured():
        return False, 'TELEGRAM_ADMIN_CHAT_ID / bot token not configured'
    edition = (
        resolve_today_advent(now) if number is None
        else resolve_advent_by_number(number, now)
    )
    if edition is None:
        return False, (
            'Сегодня нового дня адвента нет' if number is None
            else 'Нет дня адвента №{}'.format(number)
        )
    try:
        image_png = render_advent_teaser_png(edition)
        caption = build_caption(edition)
    except Exception as exc:
        logger.exception('Advent admin preview render failed')
        return False, 'Ошибка рендера: {}'.format(exc)
    return deliver_admin_photo(
        _send_photo,
        image_png=image_png,
        caption=caption,
        filename='advent-{}.png'.format(edition.number),
        success_message='Адвент, день {} → admin chat (message_id={{message_id}})'.format(edition.number),
    )


def schedule_advent_channel_post(
    *, now: datetime | None = None, force: bool = False,
    immediate: bool = False, notify_admin: bool = True,
) -> SocialQueuePost | None:
    """Render today's puzzle, schedule Telegram for 13:30 Yerevan."""
    return schedule_channel_post(
        ADVENT_CHANNEL_POST,
        now=now,
        force=force,
        immediate=immediate,
        notify_admin=notify_admin,
    )


def process_advent_channel_tick(now: datetime | None = None) -> dict[str, int]:
    return ADVENT_CHANNEL_POST.process_tick(now=now)
