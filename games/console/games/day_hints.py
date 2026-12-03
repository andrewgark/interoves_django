"""Подсказки дня простой ежедневной игры, как в Десяточке.

Консоль присылает весь список подсказок дня по порядку. Порядок задаёт
номера (#1, #2, …), у каждой подсказки своя подпись, текст (HTML) и штраф
в баллах; «открывается после» — подсказки, которые игрок должен взять
раньше (``Hint.required_hints``). Игроку их показывает обычная карточка
задания (``site/partials/task_card.html``).

Подсказки ссылаются друг на друга ключами: ``h<id>`` у сохранённых,
любая другая строка у новых.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction

from games.gameplay.give_up import GIVE_UP_DESC

MAX_HINTS = 20
DESC_MAX_LENGTH = 200
MAX_PENALTY = Decimal('1000')


class DayHintsError(Exception):
    """Ошибка в списке подсказок; текст показывается редактору."""


@dataclass(frozen=True)
class HintSpec:
    key: str
    hint_id: int | None
    desc: str
    text: str
    penalty: Decimal
    requires: tuple[str, ...]


def hint_key(hint) -> str:
    return 'h{}'.format(hint.pk)


def _penalty(raw, label: str) -> Decimal:
    value = str(raw if raw is not None else '').strip().replace(',', '.')
    if not value:
        raise DayHintsError('{}: укажите штраф (0, если бесплатная)'.format(label))
    try:
        penalty = Decimal(value)
    except InvalidOperation as exc:
        raise DayHintsError('{}: штраф должен быть числом'.format(label)) from exc
    if not penalty.is_finite():
        raise DayHintsError('{}: штраф должен быть числом'.format(label))
    if penalty < 0:
        raise DayHintsError('{}: штраф не может быть отрицательным'.format(label))
    if penalty > MAX_PENALTY:
        raise DayHintsError('{}: слишком большой штраф'.format(label))
    if penalty != penalty.quantize(Decimal('0.001')):
        raise DayHintsError('{}: не больше трёх знаков после запятой'.format(label))
    return penalty


def parse_hints(raw) -> list[HintSpec]:
    """Список из запроса консоли → проверенные подсказки по порядку."""
    if not isinstance(raw, list):
        raise DayHintsError('Подсказки: ожидался список')
    if len(raw) > MAX_HINTS:
        raise DayHintsError('Не больше {} подсказок у дня'.format(MAX_HINTS))
    specs: list[HintSpec] = []
    seen_keys: set[str] = set()
    seen_ids: set[int] = set()
    for index, item in enumerate(raw, start=1):
        label = 'Подсказка #{}'.format(index)
        if not isinstance(item, dict):
            raise DayHintsError('{}: некорректные данные'.format(label))
        key = str(item.get('key') or '').strip()
        if not key or key in seen_keys:
            raise DayHintsError('{}: некорректный ключ'.format(label))
        seen_keys.add(key)
        hint_id = None
        if item.get('id') not in (None, ''):
            try:
                hint_id = int(item['id'])
            except (TypeError, ValueError) as exc:
                raise DayHintsError('{}: некорректный id'.format(label)) from exc
            if hint_id in seen_ids:
                raise DayHintsError('{}: эта подсказка в списке дважды'.format(label))
            seen_ids.add(hint_id)
        text = str(item.get('text') or '').strip()
        if not text:
            raise DayHintsError('{}: нужен текст'.format(label))
        desc = ' '.join(str(item.get('desc') or '').split())[:DESC_MAX_LENGTH]
        requires = item.get('requires') or []
        if not isinstance(requires, list):
            raise DayHintsError('{}: некорректный список зависимостей'.format(label))
        specs.append(HintSpec(
            key=key,
            hint_id=hint_id,
            desc=desc,
            text=text,
            penalty=_penalty(item.get('penalty'), label),
            requires=tuple(dict.fromkeys(str(value) for value in requires)),
        ))
    numbers = {spec.key: index for index, spec in enumerate(specs, start=1)}
    for spec in specs:
        for required in spec.requires:
            if required not in numbers:
                raise DayHintsError(
                    'Подсказка #{}: зависит от удалённой подсказки'.format(numbers[spec.key]),
                )
            if required == spec.key:
                raise DayHintsError(
                    'Подсказка #{} не может зависеть от самой себя'.format(numbers[spec.key]),
                )
    cycle = _find_cycle(specs)
    if cycle:
        raise DayHintsError('Зависимости по кругу: {}'.format(
            ' → '.join('#{}'.format(numbers[key]) for key in cycle),
        ))
    return specs


def _find_cycle(specs: list[HintSpec]) -> list[str] | None:
    graph = {spec.key: spec.requires for spec in specs}
    state: dict[str, int] = {}  # 1 — на стеке, 2 — проверена
    stack: list[str] = []

    def visit(key):
        state[key] = 1
        stack.append(key)
        for nxt in graph[key]:
            if state.get(nxt) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if nxt not in state:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[key] = 2
        return None

    for spec in specs:
        if spec.key not in state:
            found = visit(spec.key)
            if found:
                return found
    return None


def _taken_counts(task) -> dict[int, int]:
    """Сколько игроков по-настоящему взяли каждую подсказку (без переигровок)."""
    from games.models import HintAttempt

    actors: dict[int, set] = {}
    for hint_id, *actor in (
        HintAttempt.objects.filter(hint__task=task, is_real_request=True, replay_slot__isnull=True)
        .values_list('hint_id', 'team_id', 'user_id', 'anon_key').distinct()
    ):
        actors.setdefault(hint_id, set()).add(tuple(actor))
    return {hint_id: len(keys) for hint_id, keys in actors.items()}


def hints_payload(task) -> list[dict[str, Any]]:
    """Подсказки дня для редактора консоли, по номерам."""
    from games.models import Hint

    if task is None:
        return []
    hints = sorted(
        Hint.objects.filter(task=task).exclude(desc=GIVE_UP_DESC).prefetch_related('required_hints'),
        key=lambda hint: (hint.key_sort(), hint.pk),
    )
    taken = _taken_counts(task)
    return [
        {
            'key': hint_key(hint),
            'id': hint.pk,
            'number': hint.number or '',
            'desc': hint.desc or '',
            'text': hint.text or '',
            'penalty': _format_penalty(hint.points_penalty),
            'requires': [hint_key(required) for required in hint.required_hints.all()],
            'taken': taken.get(hint.pk, 0),
        }
        for hint in hints
    ]


def _format_penalty(value) -> str:
    if value is None:
        return '0'
    text = format(Decimal(value).normalize(), 'f')
    return text


def _mark_dirty(task) -> None:
    """Пересчитать результаты дня: штрафы удалённых подсказок исчезли."""
    from games.models import GameTaskGroup

    if not task.task_group_id:
        return
    from games.daily.projection import mark_projection_dirty

    for link in GameTaskGroup.objects.filter(
        task_group_id=task.task_group_id, game__project_id='sections',
    ).select_related('game', 'task_group'):
        transaction.on_commit(
            lambda game=link.game, task_group=link.task_group:
            mark_projection_dirty(game, task_group, full=True),
        )


@transaction.atomic
def sync_hints(task, specs: list[HintSpec]) -> None:
    """Привести подсказки задания к списку: создать, поправить, удалить, перенумеровать."""
    from games.models import Hint

    # «Сдаться» не из списка редактора: её не трогаем.
    existing = {
        hint.pk: hint
        for hint in Hint.objects.select_for_update().filter(task=task).exclude(desc=GIVE_UP_DESC)
    }
    for spec in specs:
        if spec.hint_id is not None and spec.hint_id not in existing:
            raise DayHintsError('Подсказка «{}» уже удалена: обновите страницу'.format(
                spec.desc or spec.key,
            ))
    kept_ids = {spec.hint_id for spec in specs if spec.hint_id is not None}
    removed = [hint for pk, hint in existing.items() if pk not in kept_ids]
    for hint in removed:
        hint.delete()

    by_key: dict[str, Any] = {}
    for number, spec in enumerate(specs, start=1):
        hint = existing.get(spec.hint_id) if spec.hint_id is not None else Hint(task=task)
        values = {
            'number': str(number),
            'desc': spec.desc or None,
            'text': spec.text,
            'points_penalty': spec.penalty,
        }
        changed = hint.pk is None or any(
            _differs(getattr(hint, name), value) for name, value in values.items()
        )
        if changed:
            for name, value in values.items():
                setattr(hint, name, value)
            hint.save()
        by_key[spec.key] = hint

    for spec in specs:
        hint = by_key[spec.key]
        wanted = {by_key[key].pk for key in spec.requires}
        current = set(hint.required_hints.values_list('pk', flat=True))
        if wanted != current:
            hint.required_hints.set(wanted)
    if removed:
        _mark_dirty(task)
        # Hint.save tells open pages about a change; a delete does not.
        from games.realtime.track_compat import track_task_change

        track_task_change(task)


def _differs(current, wanted) -> bool:
    if isinstance(wanted, Decimal):
        return current is None or Decimal(current) != wanted
    return (current or None) != (wanted or None)


def hints_summary(task) -> str:
    """«💡 3»: сколько подсказок у дня, для строки в расписании."""
    from games.models import Hint

    count = Hint.objects.filter(task=task).count()
    return '💡 {}'.format(count) if count else ''
