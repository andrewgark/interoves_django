"""22:00 in Yerevan: every pending Alphabetty dictionary word in one admin review.

Players' suggestions no longer reach the admin chat one by one. Each evening
the integrations minute tick sends all ``Pending`` words, checked against
Russian Wikipedia titles, with a Google search for the word in quotes and
✅ / ✖️ buttons per word plus «reject the rest» under each message. A word
left undecided stays ``Pending`` and comes back the next evening.

Buttons reuse the ``abdict:*`` callbacks; ``handle_review_callback`` marks
only the pressed word's row, so the rest of the message stays usable.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from django.utils import timezone

from games.models import AlphabettyDictSuggestion

logger = logging.getLogger('application')

YEREVAN = ZoneInfo('Asia/Yerevan')
REVIEW_HOUR = 22
WORDS_PER_MESSAGE = 10
WIKI_API = 'https://ru.wikipedia.org/w/api.php'
WIKI_BATCH = 50
WIKI_TIMEOUT_SECONDS = 10
USER_AGENT = 'InterovesAlphabetty/1.0 (https://interoves.com; dictionary review)'

ARTICLE = 'article'
DISAMBIGUATION = 'disambiguation'
REDIRECT = 'redirect'
MISSING = 'missing'
UNKNOWN = 'unknown'
# A word with several title variants keeps the best one.
_RANK = {ARTICLE: 0, DISAMBIGUATION: 1, REDIRECT: 2, MISSING: 3, UNKNOWN: 4}

GROUP_FOUND = 0
GROUP_REDIRECT = 1
GROUP_MISSING = 2
GROUP_HEADINGS = {
    GROUP_FOUND: '📖 <b>Есть в Википедии</b>',
    GROUP_REDIRECT: '↪️ <b>Редирект</b>',
    GROUP_MISSING: '— <b>Нет в Википедии</b>',
}

STATUS_LABELS = {
    AlphabettyDictSuggestion.STATUS_APPROVED: '✅ в словаре',
    AlphabettyDictSuggestion.STATUS_APPROVED_ANSWER: '🎯 для загадывания',
    AlphabettyDictSuggestion.STATUS_REJECTED: '✖️ отклонено',
}


@dataclass(frozen=True)
class WikiHit:
    kind: str
    title: str = ''


@dataclass(frozen=True)
class ReviewItem:
    suggestion_id: int
    word: str
    count: int
    wiki: WikiHit

    @property
    def group(self) -> int:
        if self.wiki.kind in (ARTICLE, DISAMBIGUATION):
            return GROUP_FOUND
        if self.wiki.kind == REDIRECT:
            return GROUP_REDIRECT
        return GROUP_MISSING


# ── Wikipedia ──────────────────────────────────────────────────────────────


def _title_variants(word: str) -> list[str]:
    """«Аппорт» for the word, «ТГА» for an abbreviation: Wikipedia titles are case-sensitive after the first letter."""
    variants = [word[:1] + word[1:].lower()]
    if word not in variants:
        variants.append(word)
    return variants


def _normal(title: str) -> str:
    from games.puzzles.alphabetty.core import normalize_word

    return normalize_word(title)


def _query_titles(titles: list[str], session) -> dict[str, WikiHit]:
    response = session.get(
        WIKI_API,
        params={
            'action': 'query',
            'format': 'json',
            'formatversion': '2',
            'redirects': '1',
            'prop': 'pageprops',
            'ppprop': 'disambiguation',
            'titles': '|'.join(titles),
        },
        headers={'User-Agent': USER_AGENT},
        timeout=WIKI_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    query = response.json().get('query') or {}
    normalized = {row['from']: row['to'] for row in query.get('normalized') or []}
    redirects = {row['from']: row['to'] for row in query.get('redirects') or []}
    pages = {page.get('title'): page for page in query.get('pages') or []}

    hits: dict[str, WikiHit] = {}
    for title in titles:
        name = normalized.get(title, title)
        target = redirects.get(name)
        page = pages.get(target or name) or {}
        if not page or page.get('missing') or page.get('invalid'):
            hits[title] = WikiHit(MISSING)
            continue
        found = page.get('title') or target or name
        if target and _normal(target) != _normal(title):
            hits[title] = WikiHit(REDIRECT, found)
        elif 'disambiguation' in (page.get('pageprops') or {}):
            hits[title] = WikiHit(DISAMBIGUATION, found)
        else:
            hits[title] = WikiHit(ARTICLE, found)
    return hits


def lookup_wikipedia(words: list[str], *, session=None) -> dict[str, WikiHit]:
    """Word → its best Russian Wikipedia title match; ``UNKNOWN`` where the API failed."""
    session = session or requests.Session()
    variants = {word: _title_variants(word) for word in words}
    titles = list(dict.fromkeys(title for word in words for title in variants[word]))
    by_title: dict[str, WikiHit] = {}
    for start in range(0, len(titles), WIKI_BATCH):
        chunk = titles[start:start + WIKI_BATCH]
        try:
            by_title.update(_query_titles(chunk, session))
        except Exception:
            logger.warning('event=alphabetty_dict_review_wiki_failed titles=%s', len(chunk), exc_info=True)
    result: dict[str, WikiHit] = {}
    for word in words:
        hits = [by_title.get(title, WikiHit(UNKNOWN)) for title in variants[word]]
        result[word] = min(hits, key=lambda hit: _RANK[hit.kind])
    return result


# ── the review messages ────────────────────────────────────────────────────


def _escape(text: str) -> str:
    return html.escape(str(text), quote=True)


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def wiki_url(title: str) -> str:
    return 'https://ru.wikipedia.org/wiki/{}'.format(quote(title.replace(' ', '_')))


def google_url(word: str) -> str:
    return 'https://www.google.com/search?q={}'.format(quote('"{}"'.format(word.lower())))


def _link(url: str, label: str) -> str:
    return '<a href="{}">{}</a>'.format(_escape(url), _escape(label))


def item_lines(number: int, item: ReviewItem) -> list[str]:
    head = '{}. <b>{}</b>'.format(number, _escape(item.word))
    if item.count > 1:
        head += ' ×{}'.format(item.count)
    wiki = item.wiki
    links = []
    if wiki.kind == ARTICLE:
        links.append('📖 ' + _link(wiki_url(wiki.title), wiki.title))
    elif wiki.kind == DISAMBIGUATION:
        links.append('🔀 {} (неоднозначность)'.format(_link(wiki_url(wiki.title), wiki.title)))
    elif wiki.kind == REDIRECT:
        links.append('↪️ ' + _link(wiki_url(wiki.title), wiki.title))
    elif wiki.kind == UNKNOWN:
        links.append('❔ вики не проверена')
    links.append('🔎 ' + _link(google_url(item.word), 'Google'))
    return [head, '   ' + '   '.join(links)]


def word_row(number: int, item: ReviewItem) -> list[dict]:
    return [
        {
            'text': '{} {} ✅'.format(number, item.word),
            'callback_data': 'abdict:approve:{}'.format(item.suggestion_id),
        },
        {'text': '✖️', 'callback_data': 'abdict:reject:{}'.format(item.suggestion_id)},
    ]


def reject_rest_row() -> list[dict]:
    return [{'text': '✖️ Отклонить нерешённые', 'callback_data': 'abdict:rejectrest:0'}]


def confirm_rest_row(count: int) -> list[dict]:
    return [
        {
            'text': '⚠️ Точно отклонить {}?'.format(count),
            'callback_data': 'abdict:rejectrestok:0',
        },
        {'text': 'Отмена', 'callback_data': 'abdict:rejectrestno:0'},
    ]


def pending_items(*, session=None) -> list[ReviewItem]:
    rows = list(
        AlphabettyDictSuggestion.objects
        .filter(status=AlphabettyDictSuggestion.STATUS_PENDING)
        .values_list('pk', 'word', 'suggest_count')
    )
    if not rows:
        return []
    wiki = lookup_wikipedia([word for _pk, word, _count in rows], session=session)
    items = [ReviewItem(pk, word, count, wiki[word]) for pk, word, count in rows]
    items.sort(key=lambda item: (item.group, -item.count, item.word))
    return items


def build_review_messages(items: list[ReviewItem]) -> list[tuple[str, dict]]:
    """(text, keyboard) per message, at most ``WORDS_PER_MESSAGE`` words each."""
    total = len(items)
    chunks = [items[i:i + WORDS_PER_MESSAGE] for i in range(0, total, WORDS_PER_MESSAGE)]
    messages = []
    for index, chunk in enumerate(chunks):
        title = '🔤 <b>Словарь Алфавитки: {} {} на проверку</b>'.format(
            total, _plural(total, 'слово', 'слова', 'слов'),
        )
        if len(chunks) > 1:
            title += ' ({}/{})'.format(index + 1, len(chunks))
        lines = [title]
        rows = []
        group = None
        for offset, item in enumerate(chunk):
            number = index * WORDS_PER_MESSAGE + offset + 1
            if item.group != group:
                group = item.group
                lines.extend(['', GROUP_HEADINGS[group]])
            lines.extend(item_lines(number, item))
            rows.append(word_row(number, item))
        rows.append(reject_rest_row())
        messages.append(('\n'.join(lines), {'inline_keyboard': rows}))
    return messages


# ── the evening tick ───────────────────────────────────────────────────────


def _marker_kind(day) -> str:
    return 'alphabetty_dict_review:{}'.format(day.isoformat())


def process_dict_review_tick(now: datetime | None = None, *, session=None) -> dict[str, int]:
    """Send the review once per Yerevan day, from 22:00 until midnight."""
    from games.daily.catalog.alphabetty import ALPHABETTY_GAME_ID
    from games.models import Game
    from games.ops.telegram.bot.notify import send_admin_message
    from games.ops.telegram.bot.shadow import telegram_shadow_active
    from games.ops.telegram.channels.scheduling import _try_mark, _unmark

    now = now or timezone.now()
    local = now.astimezone(YEREVAN)
    stats = {'sent': 0, 'words': 0}
    if local.hour < REVIEW_HOUR:
        return stats
    game = Game.objects.filter(pk=ALPHABETTY_GAME_ID).first()
    if game is None:
        return stats
    kind = _marker_kind(local.date())
    if not _try_mark(game, kind):
        return stats
    if telegram_shadow_active():
        logger.info('telegram shadow would send alphabetty dict review %s', kind)
        return stats
    try:
        items = pending_items(session=session)
        stats['words'] = len(items)
        for text, keyboard in build_review_messages(items):
            if send_admin_message(text, reply_markup=keyboard, force=True):
                stats['sent'] += 1
            else:
                logger.warning('event=alphabetty_dict_review_send_failed kind=%s', kind)
    except Exception:
        _unmark(game, kind)
        raise
    if items and not stats['sent']:
        # Nothing reached the chat: let the next minute retry.
        _unmark(game, kind)
    return stats


# ── buttons ────────────────────────────────────────────────────────────────


def _row_suggestion_id(row: list[dict]) -> int | None:
    """The suggestion id of an undecided word row (✅ and ✖️ buttons)."""
    for button in row:
        data = str(button.get('callback_data', ''))
        if data.startswith('abdict:approve:'):
            try:
                return int(data.rsplit(':', 1)[1])
            except ValueError:
                return None
    return None


def _row_label(row: list[dict]) -> str:
    """«3 АППОРТ» from the row's «3 АППОРТ ✅» button."""
    text = str(row[0].get('text', '')) if row else ''
    return text[:-2] if text.endswith(' ✅') else text


def _decided_row(row: list[dict], suggestion_id: int, label: str) -> list[dict]:
    return [{
        'text': '{}: {}'.format(_row_label(row), label),
        'callback_data': 'abdict:done:{}'.format(suggestion_id),
    }]


def _is_rest_row(row: list[dict]) -> bool:
    return any(str(button.get('callback_data', '')).startswith('abdict:rejectrest') for button in row)


def is_review_markup(markup: dict | None, suggestion_id: int | None = None) -> bool:
    """True for a review message (has the «reject the rest» row), optionally holding this word."""
    rows = (markup or {}).get('inline_keyboard') or []
    if not any(_is_rest_row(row) for row in rows):
        return False
    if suggestion_id is None:
        return True
    return any(_row_suggestion_id(row) == suggestion_id for row in rows)


def _with_rest_row(rows: list[list[dict]], rest_row) -> list[list[dict]]:
    """Word rows plus the «reject the rest» row while any word is undecided."""
    words = [row for row in rows if not _is_rest_row(row)]
    if rest_row is not None and any(_row_suggestion_id(row) is not None for row in words):
        words.append(rest_row)
    return words


def mark_word(markup: dict, suggestion_id: int, label: str) -> dict:
    """The review keyboard after one word's decision; a pending confirmation resets."""
    rows = []
    for row in markup.get('inline_keyboard') or []:
        if _row_suggestion_id(row) == suggestion_id:
            rows.append(_decided_row(row, suggestion_id, label))
        else:
            rows.append(row)
    return {'inline_keyboard': _with_rest_row(rows, reject_rest_row())}


def undecided_ids(markup: dict | None) -> list[int]:
    ids = []
    for row in (markup or {}).get('inline_keyboard') or []:
        suggestion_id = _row_suggestion_id(row)
        if suggestion_id is not None:
            ids.append(suggestion_id)
    return ids


def handle_reject_rest(action: str, callback_id, chat_id, message_id, markup: dict | None) -> None:
    """«Отклонить нерешённые»: first tap asks, ✔ rejects the still-pending words of this message."""
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup
    from games.puzzles.alphabetty.suggestions import reject_suggestions

    rows = list((markup or {}).get('inline_keyboard') or [])
    ids = undecided_ids(markup)
    if not ids:
        answer_callback_query(callback_id, 'Все слова уже решены')
        if chat_id and message_id:
            edit_message_reply_markup(chat_id, message_id, reply_markup={'inline_keyboard': _with_rest_row(rows, None)})
        return

    if action == 'rejectrest':
        answer_callback_query(callback_id, 'Нажмите ещё раз, чтобы отклонить {}'.format(len(ids)))
        new_rows = _with_rest_row(rows, confirm_rest_row(len(ids)))
    elif action == 'rejectrestno':
        answer_callback_query(callback_id, 'Отменено')
        new_rows = _with_rest_row(rows, reject_rest_row())
    elif action == 'rejectrestok':
        pending = AlphabettyDictSuggestion.objects.filter(
            pk__in=ids, status=AlphabettyDictSuggestion.STATUS_PENDING,
        )
        rejected = reject_suggestions(pending)
        statuses = dict(
            AlphabettyDictSuggestion.objects.filter(pk__in=ids).values_list('pk', 'status'),
        )
        new_rows = []
        for row in rows:
            suggestion_id = _row_suggestion_id(row)
            if suggestion_id is None:
                new_rows.append(row)
                continue
            label = STATUS_LABELS.get(statuses.get(suggestion_id), '❔ не найдено')
            new_rows.append(_decided_row(row, suggestion_id, label))
        new_rows = _with_rest_row(new_rows, None)
        answer_callback_query(callback_id, '✖️ Отклонено: {}'.format(rejected))
    else:
        answer_callback_query(callback_id, 'Неизвестное действие')
        return
    if chat_id and message_id:
        edit_message_reply_markup(chat_id, message_id, reply_markup={'inline_keyboard': new_rows})
