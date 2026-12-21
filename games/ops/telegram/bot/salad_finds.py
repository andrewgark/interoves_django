"""Предложения находок в салатиках: сообщение и кнопки в Telegram.

Админ получает сообщение в админ-чат (ежедневные Салатики). Автор салатика
из Бездны или кастомного получает его уведомлением в личку бота
(``salad.find_suggestion``) с теми же кнопками. Кнопки из лички webhook
пропускает только для этого домена: здесь нажавший проверяется по
привязанному Telegram — решать может только автор салатика.

«Ответ», как и любая категория для слова-ответа, спрашивает подтверждение:
новый или убранный ответ меняет салатик у всех, кто его уже решил.
"""

from __future__ import annotations

import html
import logging

from games.models import SaladFindSuggestion
from games.puzzles.salad.find_suggestions import (
    CATEGORY_LABELS,
    PROPOSABLE,
    REJECT,
    FindSuggestionError,
    decide,
    decision_note,
    decision_options,
    live_category,
    needs_confirmation,
    salad_title,
    tally_text,
    vote_comments,
    vote_tally,
)

logger = logging.getLogger('application')

DOMAIN = 'saladfind'
CALLBACK_PREFIX = DOMAIN + ':'
S = SaladFindSuggestion
BUTTON_LABELS = {
    S.CATEGORY_EXTRA: '⬜ Не по теме',
    S.CATEGORY_NEAR: '🟦 Почти ответ',
    S.CATEGORY_RARE: '🟨 Вне зачёта',
    S.CATEGORY_ANSWER: '🟩 Ответ',
}
# «<категория>ok» подтверждает категорию: «answerok» — сделать ответом.
CONFIRM_SUFFIX = 'ok'
BACK = 'back'


def _button(text: str, action: str, suggestion_id: int) -> dict:
    return {'text': text, 'callback_data': '{}{}:{}'.format(CALLBACK_PREFIX, action, suggestion_id)}


def keyboard(suggestion: SaladFindSuggestion) -> dict:
    """Категории без текущей, по две в ряд, и «Отклонить»."""
    buttons = [_button(BUTTON_LABELS[category], category, suggestion.pk) for category in decision_options(suggestion)]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([_button('✖️ Отклонить', REJECT, suggestion.pk)])
    return {'inline_keyboard': rows}


def confirm_keyboard(suggestion: SaladFindSuggestion, category: str) -> dict:
    if category == S.CATEGORY_ANSWER:
        text = '⚠️ Точно сделать ответом?'
    else:
        text = '⚠️ Точно убрать из ответов? ({})'.format(CATEGORY_LABELS[category].lower())
    return {'inline_keyboard': [[
        _button(text, category + CONFIRM_SUFFIX, suggestion.pk),
        _button('Отмена', BACK, suggestion.pk),
    ]]}


def _confirmed_category(action: str) -> str:
    """«rareok» → «rare»; '' для прочих действий."""
    if not action.endswith(CONFIRM_SUFFIX):
        return ''
    category = action[:-len(CONFIRM_SUFFIX)]
    return category if category in PROPOSABLE else ''


def format_message(suggestion: SaladFindSuggestion, *, for_admin: bool) -> str:
    from games.ops.telegram.links import site_base_url

    word = html.escape(suggestion.word)
    current = live_category(suggestion)
    lines = [
        '🥗 <b>{}</b>'.format('Предложение убрать ответ' if current == S.CATEGORY_ANSWER else 'Предложение находки'),
        html.escape(salad_title(suggestion)),
        '',
        'Слово <b>{}</b>, сейчас: {}'.format(word, html.escape(CATEGORY_LABELS[current].lower())),
        'Предлагают: {}'.format(html.escape(tally_text(vote_tally(suggestion)) or '—')),
    ]
    for item in vote_comments(suggestion):
        lines.append('💬 {}: <i>{}</i>'.format(html.escape(item['label']), html.escape(item['text'])))
    note = decision_note(suggestion)
    if note:
        lines.append('⚠️ {}'.format(html.escape(note)))
    if for_admin:
        from games.ops.telegram.bot.people import actor_html

        first = suggestion.votes.select_related('user', 'user__profile').first()
        if first is not None:
            lines.append('От: {}'.format(actor_html(user=first.user, anon_key=first.anon_key)))
    if suggestion.page_path:
        lines += ['', '<a href="{}">Открыть салатик</a>'.format(html.escape(site_base_url() + suggestion.page_path))]
    if not for_admin:
        from django.urls import reverse

        lines.append('<a href="{}">Все предложения</a>'.format(
            html.escape(site_base_url() + reverse('ui_create_salad') + '#find-suggestions'),
        ))
    return '\n'.join(lines)


def send_admin_suggestion(suggestion_id: int) -> bool:
    from games.ops.telegram.bot.notify import send_admin_message_result

    suggestion = SaladFindSuggestion.objects.select_related('task', 'offer').filter(pk=suggestion_id).first()
    if suggestion is None or suggestion.status != S.STATUS_PENDING:
        return False
    result = send_admin_message_result(
        format_message(suggestion, for_admin=True), reply_markup=keyboard(suggestion), force=True,
    )
    message_id = (result or {}).get('message_id')
    if message_id:
        SaladFindSuggestion.objects.filter(pk=suggestion_id).update(admin_message_id=message_id)
    return bool(result)


def send_admin_comment(suggestion_id: int, vote_id: int) -> bool:
    """Комментарий, пришедший к уже отправленному предложению: ответом на его сообщение."""
    from games.models import SaladFindVote
    from games.ops.telegram.bot.notify import send_admin_message_result

    suggestion = SaladFindSuggestion.objects.select_related('task', 'offer').filter(pk=suggestion_id).first()
    vote = SaladFindVote.objects.filter(pk=vote_id, suggestion_id=suggestion_id).first()
    if suggestion is None or vote is None or not vote.comment or suggestion.status != S.STATUS_PENDING:
        return False
    text = '💬 <b>{}</b> ({}): <i>{}</i>'.format(
        html.escape(suggestion.word),
        html.escape(CATEGORY_LABELS[vote.category]),
        html.escape(vote.comment),
    )
    if not suggestion.admin_message_id:
        text = '{}\n{}'.format(html.escape(salad_title(suggestion)), text)
    result = send_admin_message_result(text, force=True, reply_to_message_id=suggestion.admin_message_id or None)
    return bool(result)


def decided_label(suggestion: SaladFindSuggestion) -> str:
    if suggestion.status == S.STATUS_APPLIED:
        return '✅ {}: {}'.format(suggestion.word, CATEGORY_LABELS[suggestion.decided_category].lower())
    if suggestion.status == S.STATUS_REJECTED:
        return '✖️ {}: отклонено'.format(suggestion.word)
    return suggestion.word


def _telegram_user(telegram_user_id):
    from games.models import Profile

    if not telegram_user_id:
        return None
    profile = (
        Profile.objects.select_related('user')
        .filter(telegram_user_id=telegram_user_id, telegram_verified=True, user__is_active=True)
        .first()
    )
    return profile.user if profile is not None else None


def handle_callback_query(callback_query: dict, *, is_admin: bool) -> None:
    """``saladfind:<действие>:<id>`` из админ-чата или из лички автора."""
    from games.ops.telegram.bot.notify import resolved_keyboard
    from games.ops.telegram.transport.api import answer_callback_query, edit_message_reply_markup

    callback_id = callback_query.get('id')
    message = callback_query.get('message') or {}
    chat_id = (message.get('chat') or {}).get('id')
    message_id = message.get('message_id')
    parts = str(callback_query.get('data') or '').split(':')
    try:
        _domain, action, raw_id = parts
        suggestion_id = int(raw_id)
    except ValueError:
        answer_callback_query(callback_id, 'Неверные данные кнопки')
        return

    suggestion = SaladFindSuggestion.objects.select_related('offer').filter(pk=suggestion_id).first()
    if suggestion is None:
        answer_callback_query(callback_id, 'Предложение не найдено', show_alert=True)
        return
    user = _telegram_user((callback_query.get('from') or {}).get('id'))
    if not is_admin:
        from games.puzzles.salad.find_suggestions import can_decide

        if not can_decide(suggestion, user):
            answer_callback_query(callback_id, 'Решать может только автор салатика', show_alert=True)
            return

    if action == 'done' or suggestion.status != S.STATUS_PENDING:
        answer_callback_query(callback_id, 'Уже решено')
        if chat_id and message_id and suggestion.status != S.STATUS_PENDING:
            edit_message_reply_markup(
                chat_id, message_id, reply_markup=resolved_keyboard(decided_label(suggestion), DOMAIN, suggestion.pk),
            )
        return
    if needs_confirmation(suggestion, action):
        answer_callback_query(callback_id, 'Подтвердите: салатик поменяется у всех, кто его решил')
        if chat_id and message_id:
            edit_message_reply_markup(chat_id, message_id, reply_markup=confirm_keyboard(suggestion, action))
        return
    if action == BACK:
        answer_callback_query(callback_id, 'Отменено')
        if chat_id and message_id:
            edit_message_reply_markup(chat_id, message_id, reply_markup=keyboard(suggestion))
        return
    decision = _confirmed_category(action) or action
    try:
        suggestion = decide(suggestion.pk, decision, by_user=user, admin=is_admin)
    except FindSuggestionError as exc:
        answer_callback_query(callback_id, str(exc)[:190], show_alert=True)
        return
    except Exception:
        logger.exception('event=salad_find_decision_failed id=%s action=%s', suggestion_id, action)
        answer_callback_query(callback_id, 'Не получилось, попробуйте ещё раз', show_alert=True)
        return
    label = decided_label(suggestion)
    answer_callback_query(callback_id, label)
    if chat_id and message_id:
        edit_message_reply_markup(chat_id, message_id, reply_markup=resolved_keyboard(label, DOMAIN, suggestion.pk))
