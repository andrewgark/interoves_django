"""Abyss decisions from the admin chat.

An author's own draft waits for a check (first entries of a new author):
"Опубликовать" / "Не публиковать". A trusted author's entry is out at once;
its message carries "Скрыть". One tap each, no note.

A player's complaint (bug report) about an Abyss puzzle carries one more row,
"Скрыть из Бездны". After complaints from several players the puzzle leaves
the lists by itself (held): "Вернуть" / "Скрыть".
"""

from __future__ import annotations

import logging

logger = logging.getLogger('application')

DOMAIN = 'abyss'


def entry_keyboard(entry) -> dict:
    from games.abyss.models import AbyssEntry

    if entry.status == AbyssEntry.STATUS_PENDING:
        row = [
            {'text': '🕳 Опубликовать', 'callback_data': '{}:publish:{}'.format(DOMAIN, entry.pk)},
            {'text': '✖️ Не публиковать', 'callback_data': '{}:hide:{}'.format(DOMAIN, entry.pk)},
        ]
    elif entry.status == AbyssEntry.STATUS_HELD:
        row = [
            {'text': '🕳 Вернуть', 'callback_data': '{}:publish:{}'.format(DOMAIN, entry.pk)},
            {'text': '✖️ Скрыть', 'callback_data': '{}:hide:{}'.format(DOMAIN, entry.pk)},
        ]
    else:
        row = [{'text': '✖️ Скрыть', 'callback_data': '{}:hide:{}'.format(DOMAIN, entry.pk)}]
    return {'inline_keyboard': [row]}


def complaint_row(entry) -> list[dict]:
    """Extra row under a bug report about a puzzle from the Abyss."""
    return [{'text': '🕳 Скрыть из Бездны', 'callback_data': '{}:hide:{}'.format(DOMAIN, entry.pk)}]


def handle_abyss_callback(action: str, entry_id: int, callback_id, chat_id, message_id) -> None:
    from games.abyss.service import AbyssError, moderate
    from games.ops.telegram.bot.notify import resolved_keyboard
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup

    if action not in ('publish', 'hide'):
        answer_callback_query(callback_id, 'Неизвестное действие')
        return
    try:
        moderate(entry_id, approve=action == 'publish')
    except AbyssError as exc:
        logger.info('telegram abyss decision refused id=%s: %s', entry_id, exc)
        answer_callback_query(callback_id, str(exc)[:190], show_alert=True)
        return
    label = '🕳 В Бездне' if action == 'publish' else '✖️ Скрыто из Бездны'
    answer_callback_query(callback_id, label)
    if chat_id and message_id:
        edit_message_reply_markup(chat_id, message_id, reply_markup=resolved_keyboard(label, DOMAIN, entry_id))
