"""Daily cryptic channel post through SocialQueuePost.

Prepared at 00:15 MSK with the other daily posts; Telegram delivers it at
20:30 MSK, two hours after Цензурка, and X, Instagram and Threads follow at
the same time. The caption carries the clue itself, so the post reads
without opening the picture.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import date, datetime

from django.utils import timezone

from games.daily.catalog.cryptic import CRYPTIC_GAME_ID, task_enumeration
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
from games.sections.hub import section_icon
from games.sections.paths import section_play_path

logger = logging.getLogger('application')

PREPARE_HOUR = 0
PREPARE_MINUTE = 15
PUBLISH_HOUR = 20
PUBLISH_MINUTE = 30
WINDOW_MINUTES = 5

# The teaser is the clue card as a new player sees it: the clue, the byline
# and the empty answer cells, without buttons, set large and centred so the
# one-line clue makes a near-square picture for the feeds.
_TEASER_CSS = '''
  .new-attempt-row .new-btn,
  .new-raddle-assist-btn,
  .cryptic-hint-btn,
  .give-up-btn,
  .new-attempt-msg,
  .new-hint-form,
  .new-taskcard__bug-btn { display: none !important; }
  .new-taskcard__body { padding: 56px 40px 64px !important; text-align: center !important; }
  .new-taskcard__body .cryptic-clue { font-size: 34px !important; line-height: 1.35 !important; margin: 0 0 40px !important; }
  .new-taskcard__body .new-taskcard__byline { font-size: 18px !important; margin: -24px 0 36px !important; }
  .new-taskcard__body .new-attempt-row { justify-content: center !important; }
'''


@dataclass
class TodayCryptic:
    game: Game
    number: int
    link: GameTaskGroup
    task: Task
    play_url: str
    screenshot_url: str
    cryptic_date: date


def publish_at_for_date(cryptic_date: date) -> datetime:
    return publish_clock(cryptic_date, PUBLISH_HOUR, PUBLISH_MINUTE)


def _escape(text) -> str:
    return html.escape(str(text), quote=False)


def _screenshot_url(game: Game, link: GameTaskGroup) -> str:
    """The share-hash URL opens a day before its date, so a preview works early."""
    return admin_url(section_play_path(game.id, link.share_hash or link.number))


def clue_line(task: Task) -> str:
    """«Пьяный мужчина же — сокровище (8)», as the clue reads on the page."""
    clue = ' '.join(str((task.tags or {}).get('cryptic_clue') or '').split())
    if not clue:
        return ''
    enumeration = task_enumeration(task)
    return '{} ({})'.format(clue, enumeration) if enumeration else clue


def resolve_cryptic_by_number(number: int, now: datetime | None = None) -> TodayCryptic | None:
    now = now or timezone.now()
    game = Game.objects.filter(id=CRYPTIC_GAME_ID).first()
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
    return TodayCryptic(
        game=game,
        number=int(number),
        link=link,
        task=task,
        play_url=admin_url(section_play_path(game.id, number)),
        screenshot_url=_screenshot_url(game, link),
        cryptic_date=(publish_at or now).astimezone(MOSCOW).date(),
    )


def resolve_today_cryptic(now: datetime | None = None) -> TodayCryptic | None:
    """The cryptic that came out today (MSK); none before the first or after the last."""
    now = now or timezone.now()
    game = Game.objects.filter(id=CRYPTIC_GAME_ID).first()
    if game is None:
        return None
    number = current_number_for(game, now)
    if number is None:
        return None
    publish_at = publish_at_for(game, number)
    if publish_at is None or publish_at.astimezone(MOSCOW).date() != now.astimezone(MOSCOW).date():
        return None
    return resolve_cryptic_by_number(number, now)


def build_caption(edition: TodayCryptic) -> str:
    clue = clue_line(edition.task)
    if not clue:
        raise ValueError('У криптика №{} нет подсказки'.format(edition.number))
    lines = [
        '{} <b>Криптик №{}</b>'.format(section_icon(CRYPTIC_GAME_ID), edition.number),
        '',
        '<i>{}</i>'.format(_escape(clue)),
    ]
    author = str((edition.task.tags or {}).get('author') or '').strip()
    if author:
        lines.append('Автор: {}'.format(_escape(author)))
    lines.extend(('', edition.play_url))
    return '\n'.join(lines)


def render_cryptic_teaser_png(edition: TodayCryptic) -> bytes:
    from games.ops.telegram.images.ladder import screenshot_page_element_png

    return screenshot_page_element_png(
        edition.screenshot_url,
        ('.new-taskcard__body',),
        viewport_width=640,
        extra_css=_TEASER_CSS,
        require_selector='.cryptic-clue',
    )


def _send_photo(*args, **kwargs):
    return send_photo(*args, **kwargs)


def _send_message(*args, **kwargs):
    return send_message(*args, **kwargs)


CRYPTIC_CHANNEL_POST = ChannelPostSpec(
    key='cryptic',
    source=SocialQueuePost.SOURCE_CRYPTIC,
    stats_key='cryptic_scheduled',
    prepare_hour=PREPARE_HOUR,
    prepare_minute=PREPARE_MINUTE,
    window_minutes=WINDOW_MINUTES,
    sync_task=False,
    warn_when_late=False,
    resolve_today=resolve_today_cryptic,
    edition_date=lambda edition: edition.cryptic_date,
    build_caption=build_caption,
    render=render_cryptic_teaser_png,
    render_failure_url=lambda edition: edition.screenshot_url,
    publish_at=publish_at_for_date,
    send_photo=_send_photo,
    send_message=_send_message,
    skip_unconfigured_message='Cryptic channel schedule skipped: Telegram channel is not configured',
    skip_unpublished_message='Cryptic channel schedule skipped: no cryptic out today',
    skip_unpublished_level='debug',
    failure_label='Криптик №{}',
    render_failure_kind='cryptic №{}',
    late_error=(
        '20:30 MSK already passed for {}; refusing immediate send. '
        'Use --now only for an intentional immediate post.'
    ),
    scheduled_when='в отложенные на 20:30 МСК',
    admin_channel_preview='Канал @interoves: Криптик №{} — {}\n\n{}',
    image_filename='cryptic-{}.png',
    render_failed_log='Cryptic channel render failed for №%s',
    prepare_failed_log='Cryptic channel post preparation failed for №%s',
    notify_render_failure_log='Failed to notify admin about cryptic render failure',
    notify_late_log='Failed to notify admin about late cryptic post',
    notify_post_failure_log='Failed to notify admin about cryptic post failure',
    notify_telegram_failure_log='Failed to notify admin about cryptic Telegram failure',
    admin_preview_failed_log='Admin preview for cryptic channel post failed',
    tick_failure_message='Cryptic channel tick failed',
    missing_today_message='Сегодня нового криптика нет',
    preview_success='Криптик №{number} → admin chat (message_id={message_id})',
    preview_render_failed_log='Cryptic admin preview render failed',
)
register_channel_post(CRYPTIC_CHANNEL_POST)


def preview_cryptic_to_admin(
    *, now: datetime | None = None, number: int | None = None,
) -> tuple[bool, str]:
    """Send the cryptic post (picture and caption) to the admin bot chat only."""
    if not telegram_admin_configured():
        return False, 'TELEGRAM_ADMIN_CHAT_ID / bot token not configured'
    edition = (
        resolve_today_cryptic(now) if number is None
        else resolve_cryptic_by_number(number, now)
    )
    if edition is None:
        return False, (
            'Сегодня нового криптика нет' if number is None
            else 'Нет криптика №{}'.format(number)
        )
    try:
        image_png = render_cryptic_teaser_png(edition)
        caption = build_caption(edition)
    except Exception as exc:
        logger.exception('Cryptic admin preview render failed')
        return False, 'Ошибка рендера: {}'.format(exc)
    return deliver_admin_photo(
        _send_photo,
        image_png=image_png,
        caption=caption,
        filename='cryptic-{}.png'.format(edition.number),
        success_message='Криптик №{} → admin chat (message_id={{message_id}})'.format(edition.number),
    )


def schedule_cryptic_channel_post(
    *, now: datetime | None = None, force: bool = False,
    immediate: bool = False, notify_admin: bool = True,
) -> SocialQueuePost | None:
    """Render today's clue, schedule Telegram for 20:30 MSK."""
    return schedule_channel_post(
        CRYPTIC_CHANNEL_POST,
        now=now,
        force=force,
        immediate=immediate,
        notify_admin=notify_admin,
    )
