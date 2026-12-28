"""Три подсказки криптика до решения, как 💡 / 💡💡 / 💡💡💡 в Лесенке.

Криптик стоит ``CRYPTIC_POINTS`` баллов, каждая подсказка снимает
``HINT_PENALTY``. Первая раскрывает теги (приёмы), вторая (только после
первой) — черту и определение, третья (только после второй) — всю разметку
подсказки без шагов, где собирается ответ. Строки ``Hint`` (штраф и порядок)
пересобирает консоль при каждом сохранении дня; игроку тексты рисуются из
разбора при показе (тег ``cryptic_hints``). Без сошедшегося разбора подсказок нет.

Отдельно от них продаются буквы ответа слева направо, по ``LETTER_PENALTY``
(``games.gameplay.letter_hints``).

Строки узнаются по ``desc``, а не по номеру: у дней с двумя подсказками
«где определение» была №1, а «разбор» — №2. Так взятые раньше подсказки
остаются теми же строками и только меняют номер.
"""

from __future__ import annotations

from decimal import Decimal

from games.puzzles.cryptic.explain import hint_htmls

CRYPTIC_POINTS = 4
HINT_PENALTY = 1
LETTER_PENALTY = Decimal('0.5')
# desc — ключ строки Hint в базе: «теги» здесь остаются, игроку пишем «приёмы».
HINT_DESCS = ('раскрыть теги', 'где определение', 'увидеть разбор')
# Кнопка 💡 / 💡💡 / 💡💡💡 и заголовок окна с подсказкой (страница криптика игрока).
HINT_BUTTONS = ('Раскрыть приёмы', 'Узнать, где определение', 'Увидеть разбор')
HINT_TITLES = ('Подсказка: приёмы', 'Подсказка: где определение', 'Подсказка: разбор')


def hint_level(hint, position: int) -> int:
    """Уровень подсказки (1 — теги, 2 — определение, 3 — разбор) по ``desc``, иначе по месту."""
    if hint.desc in HINT_DESCS:
        return HINT_DESCS.index(hint.desc) + 1
    return position


def shown_hint_html(htmls, taken_levels) -> str:
    """Что видно в окне подсказки по взятым уровням (1-based).

    Теги показываются отдельно и не пропадают; из второй и третьей видна
    старшая взятая: третья содержит вторую целиком.
    """
    taken = set(taken_levels)
    parts = []
    if 1 in taken:
        parts.append(htmls[0])
    surface = max((level for level in taken if level > 1), default=0)
    if surface:
        parts.append(htmls[surface - 1])
    return ''.join(parts)


def sync_cryptic_hints(task) -> None:
    from games.models import Hint

    tags = task.tags or {}
    htmls = hint_htmls(
        clue=str(tags.get('cryptic_clue') or ''),
        answer=task.answer or '',
        markup=str(tags.get('cryptic_markup') or ''),
        formula=str(tags.get('cryptic_formula') or ''),
    )
    from games.gameplay.give_up import GIVE_UP_DESC
    from games.gameplay.letter_hints import is_letter_hint, sync_letter_hints

    # «Сдаться» живёт своей жизнью (games.gameplay.give_up).
    rows = list(Hint.objects.filter(task=task).exclude(desc=GIVE_UP_DESC).order_by('pk'))
    if htmls is None:
        for hint in rows:
            hint.delete()
        return
    # Буквы ответа ведёт sync_letter_hints.
    rows = [hint for hint in rows if not is_letter_hint(hint)]
    by_desc = {}
    for hint in rows:
        by_desc.setdefault(hint.desc, hint)
    saved = []
    for index, (desc, html) in enumerate(zip(HINT_DESCS, htmls), start=1):
        number = str(index)
        hint = by_desc.pop(desc, None) or Hint(task=task)
        if (hint.pk is None or hint.number != number or hint.text != html
                or hint.points_penalty is None or hint.points_penalty != HINT_PENALTY):
            hint.desc, hint.number, hint.text, hint.points_penalty = desc, number, html, HINT_PENALTY
            hint.save()
        saved.append(hint)
    kept = {hint.pk for hint in saved}
    for hint in rows:
        if hint.pk not in kept:
            hint.delete()
    for previous, hint in zip(saved, saved[1:]):
        if set(hint.required_hints.values_list('pk', flat=True)) != {previous.pk}:
            hint.required_hints.set([previous])
    sync_letter_hints(task, penalty=LETTER_PENALTY)
