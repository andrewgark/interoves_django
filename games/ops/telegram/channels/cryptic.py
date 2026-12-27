"""Daily cryptic channel post through SocialQueuePost.

Prepared at 00:15 MSK with the other daily posts; Telegram delivers it at
20:30 MSK, two hours after Цензурка, and X, Instagram and Threads follow at
the same time. The caption carries the clue itself, so the post reads
without opening the picture.
"""

from __future__ import annotations

from datetime import datetime

from games.daily.catalog.cryptic import CRYPTIC_GAME_ID, task_enumeration
from games.models import Task
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels.single_answer import (
    SingleAnswerEdition,
    escape,
    register_single_answer_post,
    resolve_by_number,
    resolve_today,
)
from games.sections.hub import section_icon

PUBLISH_HOUR = 20
PUBLISH_MINUTE = 30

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

TodayCryptic = SingleAnswerEdition


def clue_line(task: Task) -> str:
    """«Пьяный мужчина же — сокровище (8)», as the clue reads on the page."""
    clue = ' '.join(str((task.tags or {}).get('cryptic_clue') or '').split())
    if not clue:
        return ''
    enumeration = task_enumeration(task)
    return '{} ({})'.format(clue, enumeration) if enumeration else clue


def resolve_cryptic_by_number(number: int, now: datetime | None = None) -> SingleAnswerEdition | None:
    return resolve_by_number(CRYPTIC_GAME_ID, number, now)


def resolve_today_cryptic(now: datetime | None = None) -> SingleAnswerEdition | None:
    """The cryptic that came out today (MSK); none before the first or after the last."""
    return resolve_today(CRYPTIC_GAME_ID, now)


def build_caption(edition: SingleAnswerEdition) -> str:
    clue = clue_line(edition.task)
    if not clue:
        raise ValueError('У криптика №{} нет подсказки'.format(edition.number))
    lines = [
        '{} <b>Криптик №{}</b>'.format(section_icon(CRYPTIC_GAME_ID), edition.number),
        '',
        '<i>{}</i>'.format(escape(clue)),
    ]
    author = str((edition.task.tags or {}).get('author') or '').strip()
    if author:
        lines.append('Автор: {}'.format(escape(author)))
    lines.extend(('', edition.play_url))
    return '\n'.join(lines)


def render_cryptic_teaser_png(edition: SingleAnswerEdition) -> bytes:
    from games.ops.telegram.images.ladder import screenshot_page_element_png

    return screenshot_page_element_png(
        edition.screenshot_url,
        ('.new-taskcard__body',),
        viewport_width=640,
        extra_css=_TEASER_CSS,
        require_selector='.cryptic-clue',
    )


CRYPTIC_POSTER = register_single_answer_post(
    game_id=CRYPTIC_GAME_ID,
    source=SocialQueuePost.SOURCE_CRYPTIC,
    publish_hour=PUBLISH_HOUR,
    publish_minute=PUBLISH_MINUTE,
    build_caption=build_caption,
    render=render_cryptic_teaser_png,
    edition_label='Криптик №{}',
    edition_log_label='cryptic №{}',
    scheduled_when='в отложенные на 20:30 МСК',
    missing_today_message='Сегодня нового криптика нет',
    resolve_today_fn=resolve_today_cryptic,
)
CRYPTIC_CHANNEL_POST = CRYPTIC_POSTER.spec
publish_at_for_date = CRYPTIC_POSTER.publish_at_for_date


def preview_cryptic_to_admin(*, now: datetime | None = None, number: int | None = None) -> tuple[bool, str]:
    """Send the cryptic post (picture and caption) to the admin bot chat only."""
    return CRYPTIC_POSTER.preview_to_admin(now=now, number=number)


def schedule_cryptic_channel_post(*, now=None, force=False, immediate=False, notify_admin=True):
    """Render today's clue, schedule Telegram for 20:30 MSK."""
    return CRYPTIC_POSTER.schedule(now=now, force=force, immediate=immediate, notify_admin=notify_admin)
