"""Abyss decisions from the admin chat.

An author's own draft waits for a check (first entries of a new author):
"Опубликовать" / "Не публиковать". A trusted author's entry is out at once;
its message carries "Скрыть". One tap each, no note.

After "Скрыть" / "Не публиковать" the bot asks for a reason as a reply
(optional): the author sees it in the notification about the hiding.

A player's complaint (bug report) about an Abyss puzzle carries one more row,
"Скрыть из Бездны". After complaints from several players the puzzle leaves
the lists by itself (held): "Вернуть" / "Скрыть".
"""

from __future__ import annotations

import html
import logging
import re

logger = logging.getLogger('application')

DOMAIN = 'abyss'
# "✖️ Скрыто из Бездны: запись #12" — the first line of the reason prompt.
HIDE_NOTE_PROMPT = '✖️ Скрыто из Бездны: запись #{}'
HIDE_NOTE_PROMPT_RE = re.compile(r'^\S+\s+Скрыто из Бездны: запись #(\d+)')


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
    if action == 'hide' and chat_id:
        _ask_hide_note(chat_id, message_id, entry_id)


def _ask_hide_note(chat_id, message_id, entry_id) -> None:
    from games.ops.telegram.transport.api import send_message

    send_message(
        chat_id,
        HIDE_NOTE_PROMPT.format(entry_id) + '\n\nПочему? Ответьте на это сообщение: причину увидит автор. '
        'Лучше в первые 2 минуты, пока уведомление не ушло ему в Telegram. Можно не отвечать.',
        reply_markup={'force_reply': True, 'input_field_placeholder': 'Причина для автора'},
        reply_to_message_id=message_id,
    )


def handle_hide_note_reply(message: dict, prompt_text: str) -> bool:
    """A reply to the reason prompt: keep it as the note the author sees."""
    from games.abyss.service import AbyssError, set_hidden_note
    from games.ops.telegram.transport.api import send_message

    match = HIDE_NOTE_PROMPT_RE.match((prompt_text or '').strip().split('\n', 1)[0])
    if not match:
        return False
    entry_id = int(match.group(1))
    chat_id = (message.get('chat') or {}).get('id')
    reply_to = message.get('message_id')
    try:
        set_hidden_note(entry_id, message.get('text') or '')
    except AbyssError as exc:
        send_message(
            chat_id, 'Запись #{}: причина не сохранена — {}'.format(entry_id, html.escape(str(exc), quote=False)),
            reply_to_message_id=reply_to,
        )
        return True
    send_message(chat_id, '✉️ Запись #{}: причину увидит автор.'.format(entry_id), reply_to_message_id=reply_to)
    return True
