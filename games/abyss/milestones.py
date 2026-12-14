"""Автору: «вашу лесенку в Бездне решили 10 человек».

Решения считаются, как в каталоге: все, кроме сдавшихся и самого автора.
Уведомление по каждому порогу одно (``once``). Порог, оставшийся далеко
позади (решений уже вдвое больше и хотя бы на 5, например накопились до
запуска Бездны), не догоняем: автор услышит о следующем.
"""

from __future__ import annotations

from games.abyss.models import AbyssEntry

SOLVE_MILESTONES = (1, 10, 50, 100)


def solve_count(entry) -> int:
    from games.models import PlayerCompletedGame

    return (
        PlayerCompletedGame.objects.filter(task_group_id=entry.task_group_id)
        .exclude(result=PlayerCompletedGame.RESULT_FAILED)
        .exclude(user_id=entry.author_id)
        .count()
    )


def solve_recorded(task_group_id, user_id) -> None:
    from games.abyss.service import abyss_public
    from games.notifications.service import notify

    if not abyss_public():
        return
    entry = AbyssEntry.objects.filter(
        task_group_id=task_group_id, status=AbyssEntry.STATUS_PUBLISHED,
    ).first()
    if entry is None or user_id == entry.author_id:
        return
    solves = solve_count(entry)
    reached = [milestone for milestone in SOLVE_MILESTONES if solves >= milestone]
    if reached and solves < max(2 * reached[-1], reached[-1] + 5):
        notify(
            entry.author_id, 'offer.abyss_solves',
            game=entry.kind, offer_id=entry.offer_id, solves=reached[-1],
        )
