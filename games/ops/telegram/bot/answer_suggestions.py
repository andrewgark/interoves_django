"""Предложенные игроками ответы (Порошки): сообщение и кнопки в админ-чате.

Кнопки ``answersug:<действие>:<id>``: «Принять» и «Почти» сначала просят
подтверждения, потому что меняют проверку у всех, кто уже отвечал.
"""

from __future__ import annotations

import html
import logging

from games.gameplay.answer_suggestion_models import AnswerSuggestion
from games.gameplay.answer_suggestions import (
    ACCEPT,
    ALMOST,
    REJECT,
    AnswerSuggestionError,
    decide,
    edition_title,
    other_accepted_answers,
)

logger = logging.getLogger('application')

DOMAIN = 'answersug'
S = AnswerSuggestion
CONFIRM_SUFFIX = 'ok'
BACK = 'back'
BUTTONS = {ACCEPT: '✅ Принять', ALMOST: '🟨 Почти', REJECT: '✖️ Отклонить'}
CONFIRM_TEXT = {
    ACCEPT: '⚠️ Точно принять? Перепроверим все ответы',
    ALMOST: '⚠️ Точно «почти»? Перепроверим все ответы',
}


def _button(text: str, action: str, suggestion_id: int) -> dict:
    return {'text': text, 'callback_data': '{}:{}:{}'.format(DOMAIN, action, suggestion_id)}


def keyboard(suggestion: AnswerSuggestion) -> dict:
    return {'inline_keyboard': [
        [_button(BUTTONS[ACCEPT], ACCEPT, suggestion.pk), _button(BUTTONS[ALMOST], ALMOST, suggestion.pk)],
        [_button(BUTTONS[REJECT], REJECT, suggestion.pk)],
    ]}


def confirm_keyboard(suggestion: AnswerSuggestion, decision: str) -> dict:
    return {'inline_keyboard': [[
        _button(CONFIRM_TEXT[decision], decision + CONFIRM_SUFFIX, suggestion.pk),
        _button('Отмена', BACK, suggestion.pk),
    ]]}


def _poem_lines(task) -> list[str]:
    from games.daily.catalog.poroshki import task_lines

    return task_lines(task)


def format_message(suggestion: AnswerSuggestion) -> str:
    from games.ops.telegram.bot.people import actor_html
    from games.ops.telegram.links import site_base_url

    task = suggestion.task
    lines = ['💬 <b>Свой ответ</b>: {}'.format(html.escape(edition_title(suggestion))), '']
    lines += ['<i>{}</i>'.format(html.escape(line)) for line in _poem_lines(task)]
    lines.append('Ответ автора: <b>{}</b>'.format(html.escape(task.answer or '')))
    others = other_accepted_answers(task)
    if others:
        lines.append('Уже принимаются: {}'.format(html.escape(', '.join(others))))
    votes = list(suggestion.votes.select_related('user', 'user__profile'))
    lines += ['', 'Предлагают: <b>{}</b>{}'.format(
        html.escape(suggestion.text), ' ({})'.format(len(votes)) if len(votes) > 1 else '',
    )]
    for vote in votes:
        who = actor_html(user=vote.user, anon_key=vote.anon_key)
        lines.append('От: {}{}'.format(who, ': <i>{}</i>'.format(html.escape(vote.comment)) if vote.comment else ''))
    if suggestion.page_path:
        lines += ['', '<a href="{}">Открыть</a>'.format(html.escape(site_base_url() + suggestion.page_path))]
    return '\n'.join(lines)


def send_admin_suggestion(suggestion_id: int) -> bool:
    from games.ops.telegram.bot.notify import send_admin_message_result

    suggestion = S.objects.select_related('task').filter(pk=suggestion_id).first()
    if suggestion is None or suggestion.status != S.STATUS_PENDING:
        return False
    result = send_admin_message_result(format_message(suggestion), reply_markup=keyboard(suggestion), force=True)
    message_id = (result or {}).get('message_id')
    if message_id:
        S.objects.filter(pk=suggestion_id).update(admin_message_id=message_id)
    return bool(result)


def send_admin_vote(suggestion_id: int, vote_id: int) -> bool:
    """Ещё один игрок предложил тот же вариант: ответом на первое сообщение."""
    from games.gameplay.answer_suggestion_models import AnswerSuggestionVote
    from games.ops.telegram.bot.notify import send_admin_message_result
    from games.ops.telegram.bot.people import actor_html

    suggestion = S.objects.select_related('task').filter(pk=suggestion_id).first()
    vote = AnswerSuggestionVote.objects.select_related('user', 'user__profile').filter(
        pk=vote_id, suggestion_id=suggestion_id,
    ).first()
    if suggestion is None or vote is None or suggestion.status != S.STATUS_PENDING:
        return False
    if not suggestion.admin_message_id:
        return send_admin_suggestion(suggestion_id)
    text = '➕ <b>{}</b> предлагает ещё {}{}'.format(
        html.escape(suggestion.text),
        actor_html(user=vote.user, anon_key=vote.anon_key),
        ': <i>{}</i>'.format(html.escape(vote.comment)) if vote.comment else '',
    )
    return bool(send_admin_message_result(text, force=True, reply_to_message_id=suggestion.admin_message_id))


def decided_label(suggestion: AnswerSuggestion) -> str:
    return {
        S.STATUS_ACCEPTED: '✅ {}: принят',
        S.STATUS_ALMOST: '🟨 {}: почти',
        S.STATUS_REJECTED: '✖️ {}: отклонён',
    }.get(suggestion.status, '{}').format(suggestion.text)


def handle_callback(action: str, suggestion_id: int, callback_id, chat_id, message_id, *, user=None) -> None:
    """Кнопка из админ-чата (``games.ops.telegram.bot.callbacks``)."""
    from games.ops.telegram.bot.notify import resolved_keyboard
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup

    suggestion = S.objects.filter(pk=suggestion_id).first()
    if suggestion is None:
        answer_callback_query(callback_id, 'Предложение не найдено', show_alert=True)
        return
    if suggestion.status != S.STATUS_PENDING:
        answer_callback_query(callback_id, 'Уже решено')
        if chat_id and message_id:
            edit_message_reply_markup(
                chat_id, message_id, reply_markup=resolved_keyboard(decided_label(suggestion), DOMAIN, suggestion.pk),
            )
        return
    if action in CONFIRM_TEXT:
        answer_callback_query(callback_id, 'Подтвердите')
        if chat_id and message_id:
            edit_message_reply_markup(chat_id, message_id, reply_markup=confirm_keyboard(suggestion, action))
        return
    if action == BACK:
        answer_callback_query(callback_id, 'Отменено')
        if chat_id and message_id:
            edit_message_reply_markup(chat_id, message_id, reply_markup=keyboard(suggestion))
        return
    decision = action[:-len(CONFIRM_SUFFIX)] if action.endswith(CONFIRM_SUFFIX) else action
    if decision not in (ACCEPT, ALMOST, REJECT) or (decision != REJECT and decision == action):
        answer_callback_query(callback_id, 'Неизвестное действие')
        return
    try:
        suggestion = decide(suggestion.pk, decision, by_user=user)
    except AnswerSuggestionError as exc:
        answer_callback_query(callback_id, str(exc)[:190], show_alert=True)
        return
    except Exception:
        logger.exception('event=answer_suggestion_decision_failed id=%s action=%s', suggestion_id, action)
        answer_callback_query(callback_id, 'Не получилось, попробуйте ещё раз', show_alert=True)
        return
    label = decided_label(suggestion)
    answer_callback_query(callback_id, label)
    if chat_id and message_id:
        edit_message_reply_markup(chat_id, message_id, reply_markup=resolved_keyboard(label, DOMAIN, suggestion.pk))
