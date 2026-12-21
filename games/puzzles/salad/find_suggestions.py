"""Игроки предлагают другую категорию для слова в салатике.

Слово приходит из выделения на сетке (дорожка) или по клику на плашку
находки, а в решённом салатике и на плашку ответа. Игрок выбирает: «Находка
не по теме», «Почти ответ», «Находка вне зачёта» или «Ответ» и может коротко
объяснить почему. Одно слово задания — одно ждущее решения предложение,
голоса игроков копятся в нём.

Кто решает:

* ежедневный Салатик и задание без автора — админ в Telegram;
* салатик из Бездны или кастомный — его автор, в личке бота и на странице
  «Мои Салатики».

Решение правит списки салатика (ответы, вне зачёта, почти ответы) и ставит
перепроверку игроков. «Не по теме» убирает слово из списков и, если его
нет в словаре находок, добавляет в общий словарь (``SaladDictWord``).

Ответ убирается из ответов, только если сетка сходится и без него: каждая
буква нужна оставшимся ответам. Иначе предложение можно лишь отклонить.
Сервер не проверяет, что игрок решил салатик: что слово — ответ, игрок и
так узнаёт из «уже ответ», а без ответа на руках предлагать нечего.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from games.daily.page.section import WORD_SALAD_GAME_ID
from games.models import (
    GameTaskGroup,
    SaladDictWord,
    SaladFindSuggestion,
    SaladFindVote,
    Task,
    WordSaladOffer,
)
from games.puzzles.salad.rules import (
    append_unique_word,
    dump_state,
    find_paths,
    format_words_text,
    grid_side,
    in_extra_dictionary,
    load_state,
    neighbours,
    normalize_word,
    parse_task_puzzle,
    removable_cells,
    validate_puzzle,
)

logger = logging.getLogger('application')

S = SaladFindSuggestion
PROPOSABLE = (S.CATEGORY_EXTRA, S.CATEGORY_NEAR, S.CATEGORY_RARE, S.CATEGORY_ANSWER)
CATEGORY_LABELS = dict(S.CATEGORY_VARIANTS)
# «Сделать X …»: в сообщениях о предложении и решении.
CATEGORY_TARGET_LABELS = {
    S.CATEGORY_EXTRA: 'Находкой не по теме',
    S.CATEGORY_RARE: 'Находкой вне зачёта',
    S.CATEGORY_NEAR: 'Почти ответом',
    S.CATEGORY_ANSWER: 'Ответом',
}
REJECT = 'reject'
MIN_WORD_LENGTH = 1
MAX_WORD_LENGTH = 25
MAX_COMMENT_LENGTH = 300
# Ждущих решения предложений от одного игрока в одном салатике.
MAX_PENDING_PER_ACTOR = 15


class FindSuggestionError(Exception):
    """Предложение или решение нельзя принять: текст показывается человеку."""


@dataclass(frozen=True)
class Target:
    recipient: str
    offer: WordSaladOffer | None
    daily_link: GameTaskGroup | None


# ── what the salad is and who decides ──────────────────────────────────────


def resolve_target(task: Task) -> Target:
    """Ежедневный (есть выпуск в игре Салатик) или без автора — админ, иначе автор."""
    daily_link = None
    offer = None
    if task.task_group_id:
        daily_link = (
            GameTaskGroup.objects.filter(task_group_id=task.task_group_id, game_id=WORD_SALAD_GAME_ID)
            .select_related('game')
            .first()
        )
        offer = (
            WordSaladOffer.objects.filter(task_group_id=task.task_group_id)
            .select_related('user')
            .first()
        )
    if daily_link is not None or offer is None or not offer.user_id:
        return Target(S.RECIPIENT_ADMIN, offer, daily_link)
    return Target(S.RECIPIENT_AUTHOR, offer, None)


def puzzle_lists(task: Task):
    """(grid, words, rare_words, near_words) или FindSuggestionError."""
    try:
        return parse_task_puzzle(task.checker_data, task.answer)
    except (TypeError, ValueError) as exc:
        raise FindSuggestionError('Это задание не Салатик') from exc


def _normalized(words) -> set[str]:
    return {normalize_word(word) for word in words or ()}


def category_of(word: str, words, rare_words, near_words) -> str:
    word = normalize_word(word)
    if word in _normalized(words):
        return S.CATEGORY_ANSWER
    if word in _normalized(near_words):
        return S.CATEGORY_NEAR
    if word in _normalized(rare_words):
        return S.CATEGORY_RARE
    if in_extra_dictionary(word):
        return S.CATEGORY_EXTRA
    return S.CATEGORY_WRONG


def word_from_path(grid, path) -> str:
    """Буквы дорожки: соседние клетки без повторов, иначе FindSuggestionError."""
    if not isinstance(path, (list, tuple)) or not path:
        raise FindSuggestionError('Выделите слово на сетке')
    try:
        cells = [int(value) for value in path]
    except (TypeError, ValueError) as exc:
        raise FindSuggestionError('Некорректная дорожка') from exc
    side = grid_side(grid)
    if len(set(cells)) != len(cells) or any(cell < 0 or cell >= len(grid) for cell in cells):
        raise FindSuggestionError('Некорректная дорожка')
    for left, right in zip(cells, cells[1:]):
        if right not in set(neighbours(left, side)):
            raise FindSuggestionError('Некорректная дорожка')
    return normalize_word(''.join(grid[cell] for cell in cells))


def traceable_word(grid, word) -> str:
    word = normalize_word(word)
    if not word or not find_paths(grid, word, limit=1):
        raise FindSuggestionError('Этого слова нет на сетке')
    return word


def _check_length(word: str) -> None:
    if len(word) < MIN_WORD_LENGTH:
        raise FindSuggestionError('Выделите слово на сетке')
    if len(word) > MAX_WORD_LENGTH:
        raise FindSuggestionError('Слишком длинное слово')


def answer_removal_error(task: Task, word: str) -> str:
    """Почему ответ не убрать из ответов; '' — можно (или слово не ответ)."""
    try:
        grid, words, rare_words, near_words = puzzle_lists(task)
    except FindSuggestionError as exc:
        return str(exc)
    word = normalize_word(word)
    remaining = [item for item in words if normalize_word(item) != word]
    if len(remaining) == len(words):
        return ''
    if not remaining:
        return '«{}» — единственный ответ: его не убрать'.format(word)
    extra = removable_cells(grid, remaining, range(len(grid)))
    if extra:
        letters = ', '.join('{} (клетка {})'.format(grid[cell], cell + 1) for cell in extra)
        return 'Без ответа «{}» лишними станут буквы {}: можно только отклонить'.format(word, letters)
    try:
        validate_puzzle(grid, remaining, rare_words, near_words)
    except ValueError as exc:
        return str(exc)
    return ''


def is_author(task: Task, user) -> bool:
    """Автор этого салатика (кроме ежедневных: там решает админ)."""
    if user is None or not getattr(user, 'is_authenticated', False) or not task.task_group_id:
        return False
    # One query on the board's hot path; the daily link only for the author's own offer.
    if not WordSaladOffer.objects.filter(task_group_id=task.task_group_id, user_id=user.pk).exists():
        return False
    return resolve_target(task).recipient == S.RECIPIENT_AUTHOR


# ── proposing ──────────────────────────────────────────────────────────────


def _actor_votes(suggestion_qs, *, user, anon_key):
    if user is not None:
        return SaladFindVote.objects.filter(suggestion__in=suggestion_qs, user=user)
    return SaladFindVote.objects.filter(suggestion__in=suggestion_qs, anon_key=anon_key, user__isnull=True)


def propose(
    task: Task,
    *,
    category: str,
    path=None,
    word: str | None = None,
    user=None,
    anon_key: str | None = None,
    page_path: str = '',
    comment: str = '',
) -> dict[str, Any]:
    """Записать голос игрока; новое предложение уходит админу или автору после коммита.

    Комментарий к уже ждущему предложению доходит отдельно: см. ``deliver_comment``.
    """
    comment = clean_comment(comment)
    if category not in PROPOSABLE:
        raise FindSuggestionError('Выберите категорию')
    if user is None and not anon_key:
        raise FindSuggestionError('Обновите страницу')
    grid, words, rare_words, near_words = puzzle_lists(task)
    if path is not None:
        word = word_from_path(grid, path)
    else:
        word = traceable_word(grid, word or '')
    _check_length(word)
    current = category_of(word, words, rare_words, near_words)
    if current == category:
        raise FindSuggestionError('«{}» уже {}'.format(word, CATEGORY_LABELS[category].lower()))
    target = resolve_target(task)
    if target.recipient == S.RECIPIENT_AUTHOR and user is not None and target.offer.user_id == user.pk:
        raise FindSuggestionError('Это ваш салатик: поменяйте списки на странице «Мои Салатики»')

    with transaction.atomic():
        # Одно ждущее предложение на слово: блокировка задания разводит одновременные голоса.
        Task.objects.select_for_update().filter(pk=task.pk).first()
        pending = SaladFindSuggestion.objects.filter(task=task, status=S.STATUS_PENDING)
        suggestion = pending.filter(word=word).first()
        vote = None
        if suggestion is not None:
            vote = _actor_votes([suggestion.pk], user=user, anon_key=anon_key).first()
        if vote is None and _actor_votes(pending, user=user, anon_key=anon_key).count() >= MAX_PENDING_PER_ACTOR:
            raise FindSuggestionError('Слишком много предложений: дождитесь решения по прежним')
        created = suggestion is None
        if created:
            suggestion = SaladFindSuggestion.objects.create(
                task=task,
                offer=target.offer,
                word=word,
                current_category=current,
                recipient=target.recipient,
                page_path=_safe_path(page_path),
            )
        elif suggestion.current_category != current:
            suggestion.current_category = current
            suggestion.save(update_fields=['current_category', 'updated_at'])
        new_comment = bool(comment) and (vote is None or vote.comment != comment)
        if vote is None:
            vote = SaladFindVote.objects.create(
                suggestion=suggestion, category=category, comment=comment,
                user=user, anon_key=None if user is not None else anon_key,
            )
        else:
            changed = []
            if vote.category != category:
                vote.category = category
                changed.append('category')
            if comment and vote.comment != comment:
                vote.comment = comment
                changed.append('comment')
            if changed:
                vote.save(update_fields=changed)
        suggestion_id = suggestion.pk
        if created:
            transaction.on_commit(lambda: deliver_new_suggestion(suggestion_id))
        elif new_comment:
            vote_id = vote.pk
            transaction.on_commit(lambda: deliver_comment(suggestion_id, vote_id))

    return {
        'ok': True,
        'word': word,
        'category': category,
        'recipient': target.recipient,
        'message': 'Отправлено автору' if target.recipient == S.RECIPIENT_AUTHOR else 'Отправлено',
    }


def clean_comment(value) -> str:
    """Одна строка без лишних пробелов, не длиннее MAX_COMMENT_LENGTH."""
    text = ' '.join(str(value or '').split())
    return text[:MAX_COMMENT_LENGTH].rstrip()


def _safe_path(value: str) -> str:
    value = str(value or '').strip()
    if not value.startswith('/') or value.startswith('//'):
        return ''
    return value[:300]


def deliver_new_suggestion(suggestion_id: int) -> None:
    """Админу — сообщение с кнопками, автору — уведомление (сайт + Telegram с кнопками)."""
    suggestion = SaladFindSuggestion.objects.select_related('offer').filter(pk=suggestion_id).first()
    if suggestion is None or suggestion.status != S.STATUS_PENDING:
        return
    try:
        if suggestion.recipient == S.RECIPIENT_AUTHOR and suggestion.offer is not None:
            from games.notifications.service import notify

            notify(suggestion.offer.user_id, 'salad.find_suggestion', suggestion_id=suggestion.pk)
        else:
            from games.ops.telegram.bot.salad_finds import send_admin_suggestion

            send_admin_suggestion(suggestion.pk)
    except Exception:
        logger.exception('event=salad_find_suggestion_delivery_failed id=%s', suggestion_id)


def deliver_comment(suggestion_id: int, vote_id: int) -> None:
    """Новый комментарий к ждущему предложению: админу ответом в чат, автору — уведомлением."""
    suggestion = SaladFindSuggestion.objects.select_related('offer').filter(pk=suggestion_id).first()
    if suggestion is None or suggestion.status != S.STATUS_PENDING:
        return
    try:
        if suggestion.recipient == S.RECIPIENT_AUTHOR and suggestion.offer is not None:
            from games.notifications.service import notify

            notify(suggestion.offer.user_id, 'salad.find_suggestion', suggestion_id=suggestion.pk)
        else:
            from games.ops.telegram.bot.salad_finds import send_admin_comment

            send_admin_comment(suggestion.pk, vote_id)
    except Exception:
        logger.exception('event=salad_find_comment_delivery_failed id=%s', suggestion_id)


# ── deciding ───────────────────────────────────────────────────────────────


def vote_tally(suggestion: SaladFindSuggestion) -> dict[str, int]:
    counts = Counter(suggestion.votes.values_list('category', flat=True))
    return {category: counts[category] for category in PROPOSABLE if counts[category]}


def live_category(suggestion: SaladFindSuggestion) -> str:
    """Категория слова в салатике сейчас: списки могли поменяться после предложения."""
    cached = getattr(suggestion, '_live_category', None)
    if cached is None:
        try:
            _grid, words, rare_words, near_words = puzzle_lists(suggestion.task)
            cached = category_of(suggestion.word, words, rare_words, near_words)
        except FindSuggestionError:
            cached = suggestion.current_category
        suggestion._live_category = cached
    return cached


def decision_note(suggestion: SaladFindSuggestion) -> str:
    """Предупреждение решающему: ответ не убрать, сетка без него не сходится."""
    if live_category(suggestion) != S.CATEGORY_ANSWER:
        return ''
    return answer_removal_error(suggestion.task, suggestion.word)


def decision_options(suggestion: SaladFindSuggestion, *, note: str | None = None) -> list[str]:
    """Категории, в которые слово можно перевести сейчас (без текущей).

    Ответ, без которого сетка не сходится, — никуда: остаётся «Отклонить».
    """
    if note is None:
        note = decision_note(suggestion)
    if note:
        return []
    current = live_category(suggestion)
    return [category for category in PROPOSABLE if category != current]


def needs_confirmation(suggestion: SaladFindSuggestion, decision: str) -> bool:
    """Новый ответ или разжалованный ответ меняет салатик у всех, кто его решил."""
    return decision in PROPOSABLE and S.CATEGORY_ANSWER in (decision, live_category(suggestion))


def can_decide(suggestion: SaladFindSuggestion, user, *, admin: bool = False) -> bool:
    """Админ решает любое; автор — только предложения по своему салатику."""
    if admin:
        return True
    if user is None or suggestion.recipient != S.RECIPIENT_AUTHOR or suggestion.offer is None:
        return False
    return suggestion.offer.user_id == user.pk


def decide(
    suggestion_id: int,
    decision: str,
    *,
    by_user=None,
    admin: bool = False,
) -> SaladFindSuggestion:
    """Применить категорию или отклонить. Повторное решение — FindSuggestionError."""
    if decision != REJECT and decision not in PROPOSABLE:
        raise FindSuggestionError('Неизвестное решение')
    with transaction.atomic():
        suggestion = (
            SaladFindSuggestion.objects.select_for_update()
            .select_related('offer', 'task')
            .filter(pk=suggestion_id)
            .first()
        )
        if suggestion is None:
            raise FindSuggestionError('Предложение не найдено')
        if not can_decide(suggestion, by_user, admin=admin):
            raise FindSuggestionError('Решать может только автор салатика')
        if suggestion.status != S.STATUS_PENDING:
            raise FindSuggestionError('Уже решено')
        if decision == REJECT:
            suggestion.status = S.STATUS_REJECTED
        else:
            apply_category(
                suggestion.task,
                suggestion.word,
                decision,
                by_user=by_user,
                source=SaladDictWord.SOURCE_ADMIN if admin else SaladDictWord.SOURCE_AUTHOR,
                suggestion=suggestion,
            )
            suggestion.status = S.STATUS_APPLIED
            suggestion.decided_category = decision
        suggestion.decided_by = by_user if getattr(by_user, 'pk', None) else None
        suggestion.decided_at = timezone.now()
        suggestion.save(update_fields=[
            'status', 'decided_category', 'decided_by', 'decided_at', 'updated_at',
        ])
        decided_id = suggestion.pk
        transaction.on_commit(lambda: notify_voters(decided_id))
    return suggestion


def notify_voters(suggestion_id: int) -> None:
    """Каждому залогиненному игроку, предложившему слово: что решили."""
    from games.notifications.service import notify

    suggestion = SaladFindSuggestion.objects.filter(pk=suggestion_id).first()
    if suggestion is None:
        return
    user_ids = set(
        suggestion.votes.filter(user__isnull=False).values_list('user_id', flat=True),
    )
    for user_id in sorted(user_ids):
        notify(user_id, 'salad.find_decided', actor=suggestion.decided_by_id, suggestion_id=suggestion.pk)


def _same_case(word: str, sample) -> str:
    """Новое слово в регистре списка: «кот» к строчным, «КОТ» к заглавным."""
    sample = [item for item in sample or () if any(ch.isalpha() for ch in item)]
    if sample and all(item == item.lower() for item in sample):
        return word.lower()
    return word


def apply_category(
    task: Task,
    word: str,
    category: str,
    *,
    by_user=None,
    source: str = SaladDictWord.SOURCE_ADMIN,
    suggestion: SaladFindSuggestion | None = None,
) -> bool:
    """Перевести слово в категорию; True, если салатик или словарь изменились.

    Списки правятся в ``checker_data`` (прочие поля полезной нагрузки
    остаются) и в предложении автора, затем ставится перепроверка игроков.
    """
    if category not in PROPOSABLE:
        raise FindSuggestionError('Неизвестная категория')
    task = Task.objects.select_for_update().get(pk=task.pk)
    grid, words, rare_words, near_words = puzzle_lists(task)
    word = normalize_word(word)
    current = category_of(word, words, rare_words, near_words)
    if current == category:
        return False
    removed_index = None
    if current == S.CATEGORY_ANSWER:
        blocker = answer_removal_error(task, word)
        if blocker:
            raise FindSuggestionError(blocker)
        removed_index = next(i for i, item in enumerate(words) if normalize_word(item) == word)

    new_rare = [item for item in rare_words if normalize_word(item) != word]
    new_near = [item for item in near_words if normalize_word(item) != word]
    new_words = [item for item in words if normalize_word(item) != word]
    if category == S.CATEGORY_ANSWER:
        new_words.append(_same_case(word, words))
    elif category == S.CATEGORY_RARE:
        new_rare.append(_same_case(word, rare_words or words))
    elif category == S.CATEGORY_NEAR:
        new_near.append(_same_case(word, near_words or words))

    dictionary_changed = False
    if category == S.CATEGORY_EXTRA and not in_extra_dictionary(word):
        SaladDictWord.objects.get_or_create(
            word=word,
            defaults={
                'source': source,
                'added_by': by_user if getattr(by_user, 'pk', None) else None,
                'suggestion': suggestion,
            },
        )
        dictionary_changed = True

    lists_changed = (new_words, new_rare, new_near) != (list(words), list(rare_words), list(near_words))
    if lists_changed:
        try:
            validate_puzzle(grid, new_words, new_rare, new_near)
        except ValueError as exc:
            raise FindSuggestionError(str(exc)) from exc
        _write_lists(task, new_words, new_rare, new_near)
        if removed_index is not None:
            _shift_hint_indices(task, removed_index)
            _shift_board_states(task, removed_index, word, category, cells=len(grid))
        offer = WordSaladOffer.objects.filter(task_group_id=task.task_group_id).first() if task.task_group_id else None
        if offer is not None and offer.kind == WordSaladOffer.KIND_FULL:
            offer.words_text = format_words_text(new_words)
            offer.rare_words_text = format_words_text(new_rare)
            offer.near_words_text = format_words_text(new_near)
            offer.save(update_fields=['words_text', 'rare_words_text', 'near_words_text', 'updated_at'])
    if lists_changed or dictionary_changed:
        _enqueue_rechecks(task)
    return lists_changed or dictionary_changed


def _write_lists(task: Task, words, rare_words, near_words) -> None:
    try:
        data = json.loads(task.checker_data or '{}')
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data['words'] = list(words)
    for key, values in (('rare_words', rare_words), ('near_words', near_words)):
        if values:
            data[key] = list(values)
        else:
            data.pop(key, None)
    task.checker_data = json.dumps(data, ensure_ascii=False)
    task.answer = ''
    # The durable recheck job below rebuilds actor projections.
    task.save(update_fields=['checker_data', 'answer'], skip_semantics_reconciliation=True)


def _shift_hint_indices(task: Task, removed_index: int) -> None:
    """Подсказки ссылаются на номер ответа: после убранного ответа номера сдвигаются.

    Подсказка к самому убранному ответу становится неверной, и перепроверка
    снимает её штраф: слово больше не ответ.
    """
    from games.models import Attempt

    changed = []
    for attempt in Attempt.manager.filter(task=task, text__contains='"hint"').only('pk', 'text'):
        try:
            payload = json.loads(attempt.text)
            index = int(payload.get('word_index'))
        except (TypeError, ValueError, AttributeError):
            continue
        if not isinstance(payload, dict) or payload.get('action') != 'hint' or index < removed_index:
            continue
        payload['word_index'] = index - 1 if index > removed_index else -1
        attempt.text = json.dumps(payload)
        changed.append(attempt)
    if changed:
        Attempt.manager.bulk_update(changed, ['text'], batch_size=500)


def _shift_board_states(task: Task, removed_index: int, word: str, category: str, *, cells: int) -> None:
    """Доски игроков сразу без убранного ответа, не дожидаясь перепроверки.

    Решённые слова и подсказки в состоянии записаны номерами ответов: без
    сдвига до перепроверки (на ежедневном салатике — минуты) доска отмечала
    бы решёнными соседние слова. Кто убранный ответ нашёл, видит его среди
    находок новой категории. Счёт и попытки пересчитает перепроверка.
    """
    from games.models import ChainTaskState

    def shifted(index):
        return index - 1 if index > removed_index else index

    changed = []
    for row in ChainTaskState.objects.filter(task=task).only('pk', 'state'):
        if not row.state:
            continue
        state = load_state(row.state, cells)
        solved = state['solved_indices']
        counts = state['hint_counts']
        if not any(index >= removed_index for index in [*solved, *counts]):
            continue
        if removed_index in solved:
            finds = state['found_extra'] if category == S.CATEGORY_EXTRA else state['found_rare_words']
            append_unique_word(finds, word)
        state['solved_indices'] = sorted(shifted(index) for index in solved if index != removed_index)
        state['hint_counts'] = {shifted(index): count for index, count in counts.items() if index != removed_index}
        state['hints'] = sorted(state['hint_counts'])
        row.state = dump_state(state)
        changed.append(row)
    if changed:
        ChainTaskState.objects.bulk_update(changed, ['state'], batch_size=500)


def _enqueue_rechecks(task: Task) -> None:
    """Перепроверка там, где в салатик играют: выпуск Салатика, иначе его игры, иначе Салатик."""
    from games.models import Game
    from games.ops.workers.jobs.salad import enqueue_word_salad_recheck

    games = []
    if task.task_group_id:
        links = list(GameTaskGroup.objects.filter(task_group_id=task.task_group_id).select_related('game'))
        salad_links = [link for link in links if link.game_id == WORD_SALAD_GAME_ID]
        games = [link.game for link in (salad_links or links)]
    if not games:
        game = Game.objects.filter(pk=WORD_SALAD_GAME_ID).first()
        games = [game] if game is not None else []
    seen = set()
    for game in games:
        if game.pk in seen:
            continue
        seen.add(game.pk)
        enqueue_word_salad_recheck(task=task, game=game, include_dictionary_scan=True)


# ── what people see ────────────────────────────────────────────────────────


def salad_title(suggestion: SaladFindSuggestion) -> str:
    """«Салатик №12 «Тема»» для ежедневного, «Салатик «Тема»» для авторского."""
    task = suggestion.task
    theme = ''
    offer = suggestion.offer
    if offer is not None and (offer.theme or '').strip():
        theme = offer.theme.strip()
    elif (task.theme or '').strip():
        from django.utils.html import strip_tags

        theme = strip_tags(task.theme).strip()
    link = None
    if task.task_group_id:
        link = GameTaskGroup.objects.filter(
            task_group_id=task.task_group_id, game_id=WORD_SALAD_GAME_ID,
        ).first()
    head = 'Салатик №{}'.format(link.number) if link is not None and link.number else 'Салатик'
    return '{} «{}»'.format(head, theme) if theme else head


def tally_text(tally: dict[str, int]) -> str:
    parts = []
    for category, count in tally.items():
        label = CATEGORY_LABELS[category]
        parts.append('{} ×{}'.format(label, count) if count > 1 else label)
    return ', '.join(parts)


def vote_comments(suggestion: SaladFindSuggestion) -> list[dict[str, str]]:
    """Комментарии игроков по порядку: категория, которую предлагал автор комментария, и текст."""
    return [
        {'category': category, 'label': CATEGORY_LABELS[category], 'text': text}
        for category, text in suggestion.votes.exclude(comment='').values_list('category', 'comment')
    ]


def decision_text(suggestion: SaladFindSuggestion) -> str:
    if suggestion.status == S.STATUS_APPLIED:
        return '«{}» теперь {}'.format(suggestion.word, CATEGORY_LABELS[suggestion.decided_category].lower())
    if suggestion.status == S.STATUS_REJECTED:
        return '«{}» оставили как есть'.format(suggestion.word)
    return ''


def serialize(suggestion: SaladFindSuggestion) -> dict[str, Any]:
    tally = vote_tally(suggestion)
    note = decision_note(suggestion)
    return {
        'id': suggestion.pk,
        'word': suggestion.word,
        'title': salad_title(suggestion),
        'offer_id': suggestion.offer_id,
        'current': live_category(suggestion),
        'current_label': CATEGORY_LABELS[live_category(suggestion)],
        'votes': tally,
        'votes_text': tally_text(tally),
        'comments': vote_comments(suggestion),
        'note': note,
        'options': [
            {'category': category, 'label': CATEGORY_LABELS[category]}
            for category in decision_options(suggestion, note=note)
        ],
        'page_path': suggestion.page_path,
        'created_at': suggestion.created_at.isoformat() if suggestion.created_at else '',
    }


def pending_for_author(user) -> list[dict[str, Any]]:
    rows = (
        SaladFindSuggestion.objects.filter(
            recipient=S.RECIPIENT_AUTHOR, status=S.STATUS_PENDING, offer__user=user,
        )
        .select_related('offer', 'task')
        .order_by('created_at')
    )
    return [serialize(row) for row in rows]
