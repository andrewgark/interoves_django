"""Channel post of a single-answer daily game (адвент, Криптики, Порошки).

One ordinary task a day. The game gives its caption, its teaser picture and
its publish time; finding the day's edition, the share-hash screenshot URL,
the ``ChannelPostSpec`` wording and the admin preview are the same for all.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from django.utils import timezone

from games.daily.page.section import MOSCOW, current_number_for, publish_at_for
from games.models import Game, GameTaskGroup, Task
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
WINDOW_MINUTES = 5


@dataclass
class SingleAnswerEdition:
    game: Game
    number: int
    link: GameTaskGroup
    task: Task
    play_url: str
    screenshot_url: str
    edition_date: date


def escape(text) -> str:
    return html.escape(str(text), quote=False)


def resolve_by_number(game_id: str, number: int, now: datetime | None = None) -> SingleAnswerEdition | None:
    now = now or timezone.now()
    game = Game.objects.filter(id=game_id).first()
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
    return SingleAnswerEdition(
        game=game,
        number=int(number),
        link=link,
        task=task,
        play_url=admin_url(section_play_path(game.id, number)),
        # The share-hash URL opens a day before its date, so a preview works early.
        screenshot_url=admin_url(section_play_path(game.id, link.share_hash or number)),
        edition_date=(publish_at or now).astimezone(MOSCOW).date(),
    )


def resolve_today(game_id: str, now: datetime | None = None) -> SingleAnswerEdition | None:
    """The edition that came out today (MSK); none before the first or after the last."""
    now = now or timezone.now()
    game = Game.objects.filter(id=game_id).first()
    if game is None:
        return None
    number = current_number_for(game, now)
    if number is None:
        return None
    publish_at = publish_at_for(game, number)
    if publish_at is None or publish_at.astimezone(MOSCOW).date() != now.astimezone(MOSCOW).date():
        return None
    return resolve_by_number(game_id, number, now)


def _send_photo(*args, **kwargs):
    return send_photo(*args, **kwargs)


def _send_message(*args, **kwargs):
    return send_message(*args, **kwargs)


@dataclass(frozen=True)
class SingleAnswerPoster:
    """A registered channel post and its admin preview."""

    game_id: str
    spec: ChannelPostSpec
    edition_label: str
    missing_today_message: str
    publish_hour: int
    publish_minute: int

    def publish_at_for_date(self, day: date) -> datetime:
        return publish_clock(day, self.publish_hour, self.publish_minute)

    def resolve_today(self, now: datetime | None = None) -> SingleAnswerEdition | None:
        return resolve_today(self.game_id, now)

    def resolve_by_number(self, number: int, now: datetime | None = None) -> SingleAnswerEdition | None:
        return resolve_by_number(self.game_id, number, now)

    def schedule(self, *, now=None, force=False, immediate=False, notify_admin=True):
        return schedule_channel_post(
            self.spec, now=now, force=force, immediate=immediate, notify_admin=notify_admin,
        )

    def preview_to_admin(self, *, now=None, number=None, render=None, build_caption=None) -> tuple[bool, str]:
        """Send the post (picture and caption) to the admin bot chat only."""
        if not telegram_admin_configured():
            return False, 'TELEGRAM_ADMIN_CHAT_ID / bot token not configured'
        edition = self.resolve_today(now) if number is None else self.resolve_by_number(number, now)
        if edition is None:
            return False, (
                self.missing_today_message if number is None
                else 'Нет: {}'.format(self.edition_label.format(number))
            )
        try:
            image_png = (render or self.spec.render)(edition)
            caption = (build_caption or self.spec.build_caption)(edition)
        except Exception as exc:
            logger.exception(self.spec.preview_render_failed_log)
            return False, 'Ошибка рендера: {}'.format(exc)
        return deliver_admin_photo(
            _send_photo,
            image_png=image_png,
            caption=caption,
            filename=self.spec.image_filename.format(edition.number),
            success_message='{} → admin chat (message_id={{message_id}})'.format(
                self.edition_label.format(edition.number),
            ),
        )


def register_single_answer_post(
    *,
    game_id: str,
    source: str,
    publish_hour: int,
    publish_minute: int,
    build_caption: Callable[[SingleAnswerEdition], str],
    render: Callable[[SingleAnswerEdition], bytes],
    edition_label: str,
    edition_log_label: str,
    scheduled_when: str,
    missing_today_message: str,
    other_networks: bool = True,
    resolve_today_fn: Callable | None = None,
) -> SingleAnswerPoster:
    """Build, register and return the poster of one single-answer game.

    ``edition_label`` — «Криптик №{}» for admin messages; ``edition_log_label``
    — «cryptic №{}» for logs. ``resolve_today_fn`` lets a game module keep its
    own patchable resolver.
    """
    log = edition_log_label.split(' ')[0].capitalize()
    clock = '{:02d}:{:02d} MSK'.format(publish_hour, publish_minute)

    def publish_at(day: date) -> datetime:
        return publish_clock(day, publish_hour, publish_minute)

    spec = ChannelPostSpec(
        key=game_id,
        source=source,
        stats_key='{}_scheduled'.format(game_id),
        prepare_hour=PREPARE_HOUR,
        prepare_minute=PREPARE_MINUTE,
        window_minutes=WINDOW_MINUTES,
        sync_task=False,
        warn_when_late=False,
        resolve_today=resolve_today_fn or (lambda now=None: resolve_today(game_id, now)),
        edition_date=lambda edition: edition.edition_date,
        build_caption=build_caption,
        render=render,
        render_failure_url=lambda edition: edition.screenshot_url,
        publish_at=publish_at,
        send_photo=_send_photo,
        send_message=_send_message,
        skip_unconfigured_message='{} channel schedule skipped: Telegram channel is not configured'.format(log),
        skip_unpublished_message='{} channel schedule skipped: no edition out today'.format(log),
        skip_unpublished_level='debug',
        failure_label=edition_label,
        render_failure_kind=edition_log_label,
        late_error=(
            clock + ' already passed for {}; refusing immediate send. '
            'Use --now only for an intentional immediate post.'
        ),
        scheduled_when=scheduled_when,
        admin_channel_preview='Канал @interoves: ' + edition_label + ' — {}\n\n{}',
        image_filename=game_id + '-{}.png',
        render_failed_log='{} channel render failed for №%s'.format(log),
        prepare_failed_log='{} channel post preparation failed for №%s'.format(log),
        notify_render_failure_log='Failed to notify admin about {} render failure'.format(game_id),
        notify_late_log='Failed to notify admin about late {} post'.format(game_id),
        notify_post_failure_log='Failed to notify admin about {} post failure'.format(game_id),
        notify_telegram_failure_log='Failed to notify admin about {} Telegram failure'.format(game_id),
        admin_preview_failed_log='Admin preview for {} channel post failed'.format(game_id),
        tick_failure_message='{} channel tick failed'.format(log),
        missing_today_message=missing_today_message,
        preview_success=edition_label.replace('{}', '{number}') + ' → admin chat (message_id={message_id})',
        preview_render_failed_log='{} admin preview render failed'.format(log),
        other_networks=other_networks,
    )
    register_channel_post(spec)
    return SingleAnswerPoster(
        game_id=game_id,
        spec=spec,
        edition_label=edition_label,
        missing_today_message=missing_today_message,
        publish_hour=publish_hour,
        publish_minute=publish_minute,
    )
