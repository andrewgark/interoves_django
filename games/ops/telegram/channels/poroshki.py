"""Daily poroshok channel post through SocialQueuePost.

Prepared at 00:15 MSK with the other daily posts; Telegram delivers it at
12:30 MSK (13:30 in Yerevan), and X, Instagram and Threads follow at the
same time. The caption carries the three lines and the author, so the post
reads without opening the picture; the source link stays off the post,
because the source shows the whole poroshok with its last line.
"""

from __future__ import annotations

from datetime import datetime

from games.daily.catalog.poroshki import POROSHKI_GAME_ID, author_byline, shown_lines, task_lines
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels.single_answer import (
    SingleAnswerEdition,
    escape,
    register_single_answer_post,
    resolve_by_number,
    resolve_today,
)
from games.sections.hub import section_icon

PUBLISH_HOUR = 12
PUBLISH_MINUTE = 30

# The teaser is the poem card as a new player sees it: three lines, the empty
# fourth line and the author, without buttons, set large for the feeds.
_TEASER_CSS = '''
  .new-attempt-row .new-btn,
  .new-raddle-assist-btn,
  .cryptic-hint-btn,
  .give-up-btn,
  .new-attempt-msg,
  .new-hint-form,
  .new-taskcard__bug-btn { display: none !important; }
  /* Wider than a phone card: the longest lines (32 letters) stay on one line. */
  .new-wrap { max-width: 700px !important; }
  .new-taskcard__body { padding: 56px 40px 56px !important; }
  .new-taskcard__body .poroshok__line { font-size: 28px !important; line-height: 1.55 !important; }
  .new-taskcard__body .new-attempt-row input[type="text"] { font-size: 28px !important; flex: 0 0 8em !important; max-width: none !important; }
  .new-taskcard__body .poroshok__gap-line input[type="text"] { flex: 0 1 6em !important; }
  .new-taskcard__body .poroshok__author { font-size: 18px !important; margin-top: 28px !important; }
'''


def resolve_poroshok_by_number(number: int, now: datetime | None = None) -> SingleAnswerEdition | None:
    return resolve_by_number(POROSHKI_GAME_ID, number, now)


def resolve_today_poroshok(now: datetime | None = None) -> SingleAnswerEdition | None:
    """The poroshok that came out today (MSK); none before the first or after the last."""
    return resolve_today(POROSHKI_GAME_ID, now)


def build_caption(edition: SingleAnswerEdition) -> str:
    lines = task_lines(edition.task)
    if len(lines) != 3:
        raise ValueError('У порошка №{} нет трёх строк'.format(edition.number))
    author = author_byline(edition.task)['name']
    if not author:
        raise ValueError('У порошка №{} не указан автор'.format(edition.number))
    return '\n'.join([
        '{} <b>Порошок №{}</b>'.format(section_icon(POROSHKI_GAME_ID), edition.number),
        '',
        '<i>{}\n…</i>'.format('\n'.join(escape(line) for line in shown_lines(lines, edition.task.answer))),
        '© {}'.format(escape(author)),
        '',
        edition.play_url,
    ])


def render_poroshok_teaser_png(edition: SingleAnswerEdition) -> bytes:
    from games.ops.telegram.images.ladder import screenshot_page_element_png

    return screenshot_page_element_png(
        edition.screenshot_url,
        ('.new-taskcard__body',),
        viewport_width=720,
        extra_css=_TEASER_CSS,
        require_selector='.poroshok',
    )


POROSHKI_POSTER = register_single_answer_post(
    game_id=POROSHKI_GAME_ID,
    source=SocialQueuePost.SOURCE_POROSHKI,
    publish_hour=PUBLISH_HOUR,
    publish_minute=PUBLISH_MINUTE,
    build_caption=build_caption,
    render=render_poroshok_teaser_png,
    edition_label='Порошок №{}',
    edition_log_label='poroshok №{}',
    scheduled_when='в отложенные на 12:30 МСК (13:30 в Ереване)',
    missing_today_message='Сегодня нового порошка нет',
    resolve_today_fn=resolve_today_poroshok,
)
POROSHKI_CHANNEL_POST = POROSHKI_POSTER.spec
publish_at_for_date = POROSHKI_POSTER.publish_at_for_date


def preview_poroshok_to_admin(*, now: datetime | None = None, number: int | None = None) -> tuple[bool, str]:
    """Send the poroshok post (picture and caption) to the admin bot chat only."""
    return POROSHKI_POSTER.preview_to_admin(now=now, number=number)


def schedule_poroshki_channel_post(*, now=None, force=False, immediate=False, notify_admin=True):
    """Render today's poroshok, schedule Telegram for 12:30 MSK."""
    return POROSHKI_POSTER.schedule(now=now, force=force, immediate=immediate, notify_admin=notify_admin)
