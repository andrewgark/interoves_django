"""Сложность заданий Бездны: та же шкала, что у ежедневных той же игры.

Задание сравнивается с ежедневными: их норма (время, ошибки, подсказки,
недорешённые), их пороги звёзд и, у вернувшихся игроков, их же прошлые
выпуски ежедневных (``calculate_unscheduled_difficulty``). Автор, решавший своё
задание, не считается. В базу ежедневных задания Бездны не попадают.

Показывается после ``MIN_SOLVERS`` решивших. Считает фоновый воркер раз в
минуту (``refresh_due``), пачками по ``REFRESH_LIMIT``: запись помечается к
пересчёту, когда кто-то начал или закончил задание, и остаётся помеченной, пока
кто-то ещё играет (бросивший становится «недорешённым» через полчаса). Частоту
ограничивает возраст задания, как у ежедневных.
"""

from __future__ import annotations

import logging

from django.db.models import Q
from django.utils import timezone

from games.abyss.kinds import get_kind
from games.abyss.models import AbyssEntry

logger = logging.getLogger('application')

MIN_SOLVERS = 5
REFRESH_LIMIT = 10
# Сложность считается у заданий, которые можно открыть по номеру.
RATED_STATUSES = (AbyssEntry.STATUS_PUBLISHED, AbyssEntry.STATUS_HELD)


def calculate(entry, *, now=None) -> dict:
    """Результат расчёта для ``entry.difficulty``; пустой dict — тип без сложности."""
    from games.daily.difficulty.core import calculate_unscheduled_difficulty
    from games.models import Game

    kind = get_kind(entry.kind)
    game = Game.objects.filter(pk=kind.game_id).first() if kind is not None else None
    if game is None:
        return {}
    result = calculate_unscheduled_difficulty(
        game, entry.task_group, now=now, exclude_actors=('user:{}'.format(entry.author_id),),
    )
    if result is None:
        return {}
    solvers = int(result['metrics'].get('completed_n') or 0)
    result['is_visible'] = bool(result['is_visible'] and solvers >= MIN_SOLVERS)
    result['is_preliminary'] = bool(result['is_visible'] and result['is_preliminary'])
    return result


def public_context(payload) -> dict | None:
    """Значок сложности (как у ежедневных) или None, пока решивших мало."""
    if not payload:
        return None
    from games.daily.difficulty.core import public_difficulty_context

    return public_difficulty_context(payload)


def mark_dirty(task_group_id) -> None:
    if task_group_id:
        AbyssEntry.objects.filter(task_group_id=task_group_id, status__in=RATED_STATUSES).update(
            difficulty_dirty=True,
        )


def _is_due(entry, now) -> bool:
    from games.daily.difficulty.core import difficulty_refresh_interval

    if entry.difficulty_at is None:
        return True
    if not entry.difficulty_dirty:
        return False
    return entry.difficulty_at + difficulty_refresh_interval(entry.published_at, now) <= now


def _public_part(payload) -> tuple:
    return (payload.get('is_visible'), payload.get('stars'), payload.get('is_preliminary'))


def refresh_due(*, now=None, limit=REFRESH_LIMIT) -> int:
    """Пересчитать до ``limit`` записей, которым пора; вернуть, сколько пересчитано."""
    now = now or timezone.now()
    entries = (
        AbyssEntry.objects.filter(status__in=RATED_STATUSES)
        .filter(Q(difficulty_dirty=True) | Q(difficulty_at__isnull=True))
        .select_related('task_group')
        .order_by('difficulty_at', 'pk')
    )
    due = [entry for entry in entries if _is_due(entry, now)]
    refreshed = 0
    public_changed = False
    for entry in due[:limit]:
        try:
            payload = calculate(entry, now=now)
        except Exception:
            logger.exception('event=abyss_difficulty_failed entry=%s', entry.pk)
            # Не повторять каждую минуту: следующая попытка по обычному интервалу.
            AbyssEntry.objects.filter(pk=entry.pk).update(difficulty_at=now)
            continue
        payload.pop('actor_rows', None)
        still_playing = bool(payload.get('in_progress_n'))
        public_changed = public_changed or _public_part(payload) != _public_part(entry.difficulty or {})
        AbyssEntry.objects.filter(pk=entry.pk).update(
            difficulty=payload, difficulty_at=now, difficulty_dirty=still_playing,
        )
        refreshed += 1
    if public_changed:
        from games.abyss.catalog import invalidate_catalog

        invalidate_catalog()
    return refreshed
