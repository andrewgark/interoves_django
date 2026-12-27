"""Номера ответов после правки списка ответов салатика.

Состояние доски (решённые слова, подсказки) и попытки-подсказки ссылаются
на ответ по номеру в списке. Если ответ убрали или ответы переставили,
номера переезжают вслед за словами сразу при сохранении задания: иначе до
перепроверки (на ежедневном салатике — минуты) доска отмечала бы решёнными
другие слова, а подсказки открывали бы буквы не того слова.

Перепроверка игроков всё равно идёт и пересчитывает счёт и попытки; здесь
только то, что игрок видит, пока она до него не дошла.
"""

from __future__ import annotations

import json

from django.db import transaction

from games.puzzles.salad.rules import (
    append_unique_word,
    dump_state,
    in_extra_dictionary,
    load_state,
    normalize_word,
)

# Подсказка к убранному ответу: проверка сочтёт её неверной и снимет штраф.
REMOVED_INDEX = -1


def answer_index_map(old_words, new_words) -> dict[int, int | None] | None:
    """Старый номер ответа → новый (None — ответ убран); None, если номера не менялись."""
    new_positions = {normalize_word(word): index for index, word in enumerate(new_words or ())}
    mapping = {
        index: new_positions.get(normalize_word(word))
        for index, word in enumerate(old_words or ())
    }
    if all(new == old for old, new in mapping.items()):
        return None
    return mapping


def reindex_answers(task, old_words, mapping, *, cells, rare_words=(), near_words=()) -> None:
    """Перевести подсказки и доски игроков на новые номера ответов."""
    side = {normalize_word(word) for word in [*(rare_words or ()), *(near_words or ())]}
    removed = {index: normalize_word(old_words[index]) for index, new in mapping.items() if new is None}
    with transaction.atomic():
        _reindex_hints(task, mapping)
        _reindex_boards(task, mapping, removed=removed, side=side, cells=cells)


def _reindex_hints(task, mapping) -> None:
    from games.models import Attempt

    changed = []
    for attempt in Attempt.manager.filter(task=task, text__contains='"hint"').only('pk', 'text'):
        try:
            payload = json.loads(attempt.text)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict) or payload.get('action') != 'hint':
            continue
        try:
            index = int(payload.get('word_index'))
        except (TypeError, ValueError):
            continue
        if index not in mapping:
            continue
        new = mapping[index]
        new = REMOVED_INDEX if new is None else new
        if new == index:
            continue
        payload['word_index'] = new
        attempt.text = json.dumps(payload)
        changed.append(attempt)
    if changed:
        Attempt.manager.bulk_update(changed, ['text'], batch_size=500)


def _reindex_boards(task, mapping, *, removed, side, cells) -> None:
    """Доски по номерам; найденный убранный ответ встаёт в находки своей новой категории.

    Строки досок блокируются по порядку ключа: ход игрока держит свою строку,
    и пересчёт дожидается его конца, а следующий ход видит уже новые номера.
    """
    from games.models import ChainTaskState

    changed = []
    rows = ChainTaskState.objects.select_for_update().filter(task=task).order_by('pk').only('pk', 'state')
    for row in rows:
        if not row.state:
            continue
        state = load_state(row.state, cells)
        solved = state['solved_indices']
        counts = state['hint_counts']
        if not any(index in mapping and mapping[index] != index for index in [*solved, *counts]):
            continue
        for index in solved:
            name = removed.get(index)
            if not name:
                continue
            if name in side:
                append_unique_word(state['found_rare_words'], name)
            elif in_extra_dictionary(name):
                append_unique_word(state['found_extra'], name)
        state['solved_indices'] = sorted(
            mapping.get(index, index) for index in solved if mapping.get(index, index) is not None
        )
        state['hint_counts'] = {
            mapping.get(index, index): count
            for index, count in counts.items()
            if mapping.get(index, index) is not None
        }
        state['hint_reveals'] = {
            mapping.get(index, index): count
            for index, count in state['hint_reveals'].items()
            if mapping.get(index, index) is not None
        }
        state['hints'] = sorted(state['hint_counts'])
        row.state = dump_state(state)
        changed.append(row)
    if changed:
        ChainTaskState.objects.bulk_update(changed, ['state'], batch_size=500)
