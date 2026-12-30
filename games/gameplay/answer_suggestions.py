"""Игрок предлагает свой ответ к заданию с одним ответом (Порошки: своя концовка).

Предлагать может тот, кто задание уже решил или сдался: он знает ответ
автора и предлагает именно другой. Одинаковые варианты (по ключу проверки
``puzzlehunt``) складываются в одно предложение с голосами. Админ решает
кнопками в админ-чате (``games.ops.telegram.bot.answer_suggestions``):

* «Принять» — вариант становится правильным ответом, все отправленные
  ответы перепроверяются, на странице он в «Также принимаются»;
* «Почти» — строка «? вариант»: попытка не засчитается, но игрок увидит
  «Продолжайте!»;
* «Отклонить».

Предложившим с аккаунтом приходит уведомление о решении.
Какие игры принимают предложения, решает реестр (``answer_suggestions``).
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from games.gameplay.answer_suggestion_models import AnswerSuggestion, AnswerSuggestionVote
from games.models import Attempt, Task
from games.puzzles.core.check_runtime import PuzzlehuntChecker
from games.puzzles.core.normalize_ops import normalize

logger = logging.getLogger('application')

S = AnswerSuggestion
ACCEPT = 'accept'
ALMOST = 'almost'
REJECT = 'reject'
DECISIONS = {ACCEPT: S.STATUS_ACCEPTED, ALMOST: S.STATUS_ALMOST, REJECT: S.STATUS_REJECTED}
MAX_TEXT_LENGTH = 60
MAX_COMMENT_LENGTH = 300
# Сколько вариантов к одному заданию может ждать решения от одного игрока.
MAX_PENDING_PER_ACTOR = 3


class AnswerSuggestionError(Exception):
    """Предложение не принято или решение не применить: текст для игрока или админа."""


def answer_key(text) -> str:
    """Как ответы сравнивает проверка: «Рот в рот» и «ротврот» — один ответ."""
    return normalize(str(text or ''), PuzzlehuntChecker.OPS)


def clean_text(value, limit) -> str:
    return ' '.join(str(value or '').split())[:limit].rstrip()


def accepted_answers(task) -> list[str]:
    """Правильные ответы задания в порядке ``checker_data``; первым — ответ автора."""
    out = []
    for raw in str(getattr(task, 'checker_data', '') or '').split('\n'):
        line = raw.strip()
        if line and not line.startswith('?'):
            out.append(line)
    return out


def other_accepted_answers(task) -> list[str]:
    """«Также принимаются»: правильные ответы, кроме ответа автора."""
    main = answer_key(getattr(task, 'answer', ''))
    seen, out = {main}, []
    for line in accepted_answers(task):
        key = answer_key(line)
        if key and key not in seen:
            seen.add(key)
            out.append(line)
    return out


def _game_takes_suggestions(task) -> bool:
    from games.abyss.kinds import get_kind
    from games.daily.registry import get_daily_game
    from games.models import GameTaskGroup

    game_ids = list(
        GameTaskGroup.objects.filter(task_group_id=task.task_group_id).values_list('game_id', flat=True)
    )
    entry = _abyss_entry(task)
    kind = get_kind(entry.kind) if entry is not None else None
    if kind is not None:
        game_ids.append(kind.game_id)
    return any(
        (definition := get_daily_game(game_id)) is not None and definition.answer_suggestions
        for game_id in game_ids
    )


def _abyss_entry(task):
    """Запись Бездны, где задание решают без места в расписании, или None."""
    from games.abyss.models import AbyssEntry

    return AbyssEntry.objects.filter(
        task_group_id=task.task_group_id, status=AbyssEntry.STATUS_PUBLISHED,
    ).first()


def _finished(task, *, user, anon_key) -> bool:
    """Решил или сдался: у «Сдаться» тоже засчитанная попытка с ответом автора."""
    attempts = Attempt.manager.filter(task=task, status='Ok', replay_slot__isnull=True)
    if user is not None:
        return attempts.filter(user=user).exists()
    return bool(anon_key) and attempts.filter(anon_key=anon_key, user__isnull=True).exists()


def _actor_votes(qs, *, user, anon_key):
    if user is not None:
        return qs.filter(user=user)
    return qs.filter(anon_key=anon_key, user__isnull=True)


def propose(task: Task, *, text: str, comment: str = '', user=None, anon_key=None, page_path: str = ''):
    """Голос за вариант; ``(suggestion, created)``. Ошибки — AnswerSuggestionError."""
    if user is None and not anon_key:
        raise AnswerSuggestionError('Обновите страницу')
    if not _game_takes_suggestions(task):
        raise AnswerSuggestionError('К этому заданию нельзя предложить ответ')
    text = clean_text(text, MAX_TEXT_LENGTH)
    key = answer_key(text)
    if not key:
        raise AnswerSuggestionError('Напишите свой вариант')
    if not _finished(task, user=user, anon_key=anon_key):
        raise AnswerSuggestionError('Предложить свой вариант можно после решения')
    if key in {answer_key(line) for line in accepted_answers(task)}:
        raise AnswerSuggestionError('Такой ответ уже принимается')
    comment = clean_text(comment, MAX_COMMENT_LENGTH)
    with transaction.atomic():
        Task.objects.select_for_update().filter(pk=task.pk).first()
        suggestion = S.objects.filter(task=task, key=key).order_by('-created_at').first()
        if suggestion is not None and suggestion.status != S.STATUS_PENDING:
            if suggestion.status == S.STATUS_REJECTED:
                raise AnswerSuggestionError('Этот вариант уже предлагали, и он не подошёл')
            if suggestion.status == S.STATUS_ALMOST:
                raise AnswerSuggestionError('Этот вариант уже рассмотрели: он засчитывается как «почти»')
        votes = AnswerSuggestionVote.objects.filter(suggestion__task=task)
        if suggestion is not None and _actor_votes(votes.filter(suggestion=suggestion), user=user, anon_key=anon_key).exists():
            raise AnswerSuggestionError('Вы уже предложили этот вариант')
        pending = _actor_votes(votes.filter(suggestion__status=S.STATUS_PENDING), user=user, anon_key=anon_key)
        if pending.count() >= MAX_PENDING_PER_ACTOR:
            raise AnswerSuggestionError('Сначала дождитесь решения по прошлым вариантам')
        created = suggestion is None
        if created:
            suggestion = S.objects.create(task=task, text=text, key=key, page_path=_safe_path(page_path))
        vote = AnswerSuggestionVote.objects.create(
            suggestion=suggestion, user=user, anon_key=None if user is not None else anon_key, comment=comment,
        )
        suggestion_id, vote_id = suggestion.pk, vote.pk
        transaction.on_commit(lambda: deliver(suggestion_id, vote_id, created=created))
    return suggestion, created


def _safe_path(value: str) -> str:
    value = str(value or '').strip()
    if not value.startswith('/') or value.startswith('//'):
        return ''
    return value[:300]


def deliver(suggestion_id: int, vote_id: int, *, created: bool) -> None:
    """Новое предложение — сообщением с кнопками в админ-чат, новый голос — ответом на него."""
    from games.ops.telegram.bot import answer_suggestions as bot

    try:
        if created:
            bot.send_admin_suggestion(suggestion_id)
        else:
            bot.send_admin_vote(suggestion_id, vote_id)
    except Exception:
        logger.exception('event=answer_suggestion_delivery_failed id=%s', suggestion_id)


def decide(suggestion_id: int, decision: str, *, by_user=None) -> AnswerSuggestion:
    """Принять, «почти» или отклонить; повторное решение — AnswerSuggestionError."""
    status = DECISIONS.get(decision)
    if status is None:
        raise AnswerSuggestionError('Неизвестное решение')
    with transaction.atomic():
        suggestion = S.objects.select_for_update().select_related('task').filter(pk=suggestion_id).first()
        if suggestion is None:
            raise AnswerSuggestionError('Предложение не найдено')
        if suggestion.status != S.STATUS_PENDING:
            raise AnswerSuggestionError('Уже решено')
        task = Task.objects.select_for_update().get(pk=suggestion.task_id)
        if status in (S.STATUS_ACCEPTED, S.STATUS_ALMOST):
            _add_line(task, suggestion.text if status == S.STATUS_ACCEPTED else '? ' + suggestion.text)
        suggestion.status = status
        suggestion.decided_by = by_user if getattr(by_user, 'pk', None) else None
        suggestion.decided_at = timezone.now()
        suggestion.save(update_fields=['status', 'decided_by', 'decided_at', 'updated_at'])
        decided_id = suggestion.pk
        transaction.on_commit(lambda: notify_voters(decided_id))
    return suggestion


def _add_line(task: Task, line: str) -> None:
    """Дописать строку в ``checker_data`` и перепроверить все ответы задания."""
    lines = [raw for raw in str(task.checker_data or '').split('\n') if raw.strip()]
    lines.append(line)
    task.checker_data = '\n'.join(lines)
    task.save(update_fields=['checker_data'])
    task_id = task.pk

    def recheck():
        from games.ops.workers.jobs.recheck import recheck_full

        fresh = Task.objects.filter(pk=task_id).first()
        if fresh is not None:
            recheck_full(None, task=fresh)

    transaction.on_commit(recheck, robust=True)


def notify_voters(suggestion_id: int) -> None:
    from games.notifications.service import notify

    suggestion = S.objects.filter(pk=suggestion_id).first()
    if suggestion is None:
        return
    user_ids = set(suggestion.votes.filter(user__isnull=False).values_list('user_id', flat=True))
    for user_id in sorted(user_ids):
        notify(user_id, 'answer.suggestion_decided', actor=suggestion.decided_by_id, suggestion_id=suggestion.pk)


def edition_title(suggestion: AnswerSuggestion) -> str:
    """«Порошок №12»: номер выпуска, где задание стоит в расписании; в Бездне — «Порошок №Б-3»."""
    from games.abyss.kinds import get_kind
    from games.models import GameTaskGroup
    from games.task_group.titles import edition_game_title

    link = (
        GameTaskGroup.objects.select_related('game')
        .filter(task_group_id=suggestion.task.task_group_id).order_by('pk').first()
    )
    if link is None:
        entry = _abyss_entry(suggestion.task)
        kind = get_kind(entry.kind) if entry is not None else None
        return '{} №{}'.format(kind.label, entry.label) if kind is not None else 'Задание'
    return '{} №{}'.format(edition_game_title(link.game), link.number)


def decision_text(suggestion: AnswerSuggestion) -> str:
    return {
        S.STATUS_ACCEPTED: '«{}» теперь тоже правильный ответ',
        S.STATUS_ALMOST: '«{}» засчитывается как «почти»: игрок увидит «Продолжайте!»',
        S.STATUS_REJECTED: '«{}» не подошёл',
    }.get(suggestion.status, '«{}» ждёт решения').format(suggestion.text)
