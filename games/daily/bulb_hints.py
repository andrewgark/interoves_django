"""Подсказка 💡 у кнопки «Проверить» в играх с одним ответом.

Игра включает их ключом ``bulb_hints_key`` в реестре. Строки ``Hint`` дают
штраф и порядок; тексты рисует набор подсказок игры при показе
(``BulbHintSet.htmls``), поэтому они не отстают от данных задания.
Уровень подсказки узнаётся по ``Hint.desc``, а не по номеру.

Если вместе со следующей подсказкой можно открыть букву ответа
(``games.gameplay.letter_hints``), 💡 спрашивает, что взять. Если открыть можно
только букву, на кнопке лампочка с «А».
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class BulbHintSet:
    # ``Hint.desc`` каждого уровня, по порядку.
    descs: tuple[str, ...]
    # Подсказка на кнопке (tooltip) и заголовок окна с подсказкой.
    buttons: tuple[str, ...]
    titles: tuple[str, ...]
    # Task → HTML каждого уровня, или None, если подсказок у задания нет.
    htmls: Callable[[object], Optional[list[str]]]
    # Что видно по взятым уровням (1-based); по умолчанию все взятые подряд.
    shown_html: Optional[Callable[[list[str], set[int]], str]] = None
    # Буквы (games.gameplay.letter_hints) продолжают уровни, а не выбираются вместе с ними.
    letters_after_levels: bool = False
    # Names of the hints for this task, when they depend on it; else ``buttons``.
    task_buttons: Callable | None = None
    # Task, взятые номера → HTML открытых букв под текстами уровней.
    letters_html: Optional[Callable[[object, set[str]], str]] = None

    def level(self, hint, position: int) -> int:
        if hint.desc in self.descs:
            return self.descs.index(hint.desc) + 1
        return position

    def shown(self, htmls: list[str], taken_levels: set[int]) -> str:
        if self.shown_html is not None:
            return self.shown_html(htmls, taken_levels)
        return ''.join(htmls[level - 1] for level in sorted(taken_levels))


def _cryptic_set() -> BulbHintSet:
    from games.puzzles.cryptic.explain import hint_htmls
    from games.puzzles.cryptic.hints import HINT_BUTTONS, HINT_DESCS, HINT_TITLES, shown_hint_html

    def htmls(task):
        tags = getattr(task, 'tags', None) or {}
        return hint_htmls(
            clue=str(tags.get('cryptic_clue') or ''), answer=getattr(task, 'answer', '') or '',
            markup=str(tags.get('cryptic_markup') or ''), formula=str(tags.get('cryptic_formula') or ''),
        )

    return BulbHintSet(HINT_DESCS, HINT_BUTTONS, HINT_TITLES, htmls, shown_hint_html)


def _poroshki_set() -> BulbHintSet:
    from games.daily.catalog.poroshki import (
        HINT_BUTTONS,
        HINT_DESCS,
        HINT_TITLES,
        hint_buttons,
        hint_htmls,
        letters_html,
    )

    return BulbHintSet(
        HINT_DESCS, HINT_BUTTONS, HINT_TITLES, hint_htmls,
        letters_after_levels=True, letters_html=letters_html, task_buttons=hint_buttons,
    )


_SETS: dict[str, Callable[[], BulbHintSet]] = {
    'cryptic': _cryptic_set,
    'poroshki': _poroshki_set,
}


def bulb_hint_set(game) -> BulbHintSet | None:
    from games.daily.registry import get_daily_game

    definition = get_daily_game(getattr(game, 'id', None))
    factory = _SETS.get(definition.bulb_hints_key or '') if definition is not None else None
    return factory() if factory is not None else None


def has_bulb_hints(game) -> bool:
    from games.daily.registry import get_daily_game

    definition = get_daily_game(getattr(game, 'id', None))
    return bool(definition is not None and definition.bulb_hints_key in _SETS)


def bulb_hints_state(game, task, ai) -> dict | None:
    """Взятые подсказки и следующая: для кнопки у «Проверить» и окна подсказки.

    ``html`` — что видно по взятым; ``next`` — Hint для кнопки или None,
    ``button`` — что она откроет.
    ``points_left`` — сколько баллов сейчас можно получить за задание.
    ``letter`` — Hint следующей буквы ответа или None, ``letter_button`` — его название.
    """
    from django.utils.safestring import mark_safe

    hint_set = bulb_hint_set(game)
    if hint_set is None or task is None:
        return None
    hints = sorted(task.get_hints(), key=lambda h: h.key_sort())
    if not hints:
        return None
    htmls = hint_set.htmls(task)
    if htmls is None:
        return None
    from games.gameplay.give_up import taken_hint_numbers
    from games.gameplay.letter_hints import is_letter_hint, letter_hints, letter_position

    taken = set(taken_hint_numbers(ai))
    leveled = [(hint_set.level(h, index), h) for index, h in enumerate(
        (h for h in hints if not is_letter_hint(h)), start=1)]
    leveled = [(lvl, h) for lvl, h in leveled if 1 <= lvl <= len(htmls)]
    levels = {lvl for lvl, h in leveled if h.number in taken}
    level = max(levels, default=0)
    next_index, nxt = next(((lvl, h) for lvl, h in leveled if h.number not in taken), (0, None))
    letter = next((h for h in letter_hints(task) if h.number not in taken), None)
    if hint_set.letters_after_levels and nxt is not None:
        letter = None
    html = hint_set.shown(htmls, levels) if level else ''
    if html and hint_set.letters_html is not None:
        html += hint_set.letters_html(task, taken)
    return {
        'level': level,
        'title': hint_set.titles[level - 1] if level else '',
        'html': mark_safe(html),
        'next': nxt,
        'button': (hint_set.task_buttons(task) if hint_set.task_buttons else hint_set.buttons)[next_index - 1] if nxt else '',
        'letter': letter,
        # What the task is still worth, for the hint dialog.
        'points_left': max(0, task.get_points() - (ai.get_sum_hint_penalty() if ai is not None else 0)),
        'letter_button': 'Открыть {}-ю букву'.format(letter_position(letter)) if letter else '',
    }
