"""Подсказка «открыть букву» у заданий с одним ответом (Криптики, Порошки).

Каждая буква — своя строка ``Hint`` («буква 1», «буква 2»…), и каждая
следующая требует предыдущую. Поэтому штрафы, порядок и результаты считает
обычный учёт подсказок. Последнюю букву ответа не продаём: иначе подсказка
решала бы задание сама.

Номера идут от 901: после обычных подсказок и перед «сдаться» (999). По ним
буквы узнаются там, где от подсказки остался только номер (таблицы, снимки).
"""

from __future__ import annotations

import re

LETTER_NUMBER_BASE = 900
MAX_LETTER_HINTS = 98
_DESC_RE = re.compile(r'буква (\d+)')
# Буква слова Лесенки: «3.слово.буква» (raddle_letter_hint).
_LADDER_NUMBER_RE = re.compile(r'3\.\d+\.\d+')
# Латиница — для концовок Порошков вроде «ok».
_LETTER_RE = re.compile(r'[A-Za-zА-ЯЁа-яё]')


def letter_desc(position: int) -> str:
    return 'буква {}'.format(position)


def letter_position(hint) -> int | None:
    """Какую по счёту букву открывает строка ``Hint``; None — это не буква."""
    match = _DESC_RE.fullmatch(getattr(hint, 'desc', None) or '')
    return int(match.group(1)) if match else None


def is_letter_hint(hint) -> bool:
    return letter_position(hint) is not None


def is_letter_number(number) -> bool:
    text = str(number or '')
    if _LADDER_NUMBER_RE.fullmatch(text):
        return True
    return text.isdecimal() and LETTER_NUMBER_BASE < int(text) <= LETTER_NUMBER_BASE + MAX_LETTER_HINTS


def answer_letters(answer) -> str:
    return ''.join(_LETTER_RE.findall(str(answer or ''))).upper()


def letter_hints(task) -> list:
    """Строки букв задания по порядку."""
    rows = [(letter_position(hint), hint) for hint in task.get_hints()]
    return [hint for _position, hint in sorted(
        ((position, hint) for position, hint in rows if position is not None), key=lambda row: row[0],
    )]


def opened_letters(task, ai) -> str:
    """Первые буквы ответа, которые игрок уже открыл."""
    from games.gameplay.give_up import taken_hint_numbers

    taken = set(taken_hint_numbers(ai))
    if not taken:
        return ''
    # Буквы открываются по порядку: последняя взятая — их число.
    count = max((letter_position(hint) for hint in letter_hints(task) if hint.number in taken), default=0)
    return answer_letters(task.answer)[:count]


def sync_letter_hints(task, *, penalty, first=1, after=None) -> None:
    """Привести строки букв к длине ответа. Взятые остаются теми же строками.

    ``first`` — с какой буквы начинать, если предыдущие открывает обычная
    подсказка ``after``: тогда первая из строк требует её.
    """
    from games.models import Hint

    wanted = min(max(0, len(answer_letters(task.answer)) - 1), MAX_LETTER_HINTS)
    existing = {}
    for hint in Hint.objects.filter(task=task).order_by('pk'):
        position = letter_position(hint)
        if position is None:
            continue
        if not first <= position <= wanted or position in existing:
            hint.delete()
        else:
            existing[position] = hint
    previous = after
    for position in range(first, wanted + 1):
        number = str(LETTER_NUMBER_BASE + position)
        hint = existing.get(position) or Hint(task=task, desc=letter_desc(position), text='')
        if hint.pk is None or hint.number != number or hint.points_penalty != penalty:
            hint.number, hint.points_penalty = number, penalty
            hint.save()
        required = {previous.pk} if previous is not None else set()
        if set(hint.required_hints.values_list('pk', flat=True)) != required:
            hint.required_hints.set(required)
        previous = hint
