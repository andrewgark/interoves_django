"""Каталог Бездны: строки для страницы /abyss/ и для карточки на главной.

Рейтинг и число решивших считаются при каждом показе: заданий пока десятки,
а Like и PlayerCompletedGame ищутся по индексу task_group. Когда каталог
вырастет, счётчики можно будет кешировать в AbyssEntry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Count

from games.abyss.kinds import ABYSS_KINDS, author_name, get_kind
from games.abyss.models import AbyssEntry

SORT_BEST = 'best'
SORT_NEW = 'new'
SORTS = (SORT_BEST, SORT_NEW)
# Процент лайков показываем, когда голосов хватает, чтобы он что-то значил.
MIN_VOTES_FOR_PERCENT = 3
HUB_TEASER_SIZE = 3


@dataclass
class AbyssRow:
    entry_id: int
    kind: str
    kind_label: str
    ph_icon: str
    title: str
    author: str
    play_url: str
    published_at: datetime | None
    likes: int = 0
    dislikes: int = 0
    solves: int = 0
    is_solved: bool = False
    is_started: bool = False
    score: float = 0.0

    @property
    def votes(self) -> int:
        return self.likes + self.dislikes

    @property
    def like_percent(self) -> int | None:
        if self.votes < MIN_VOTES_FOR_PERCENT:
            return None
        return round(100 * self.likes / self.votes)


def wilson_lower_bound(likes: int, dislikes: int, z: float = 1.96) -> float:
    """Нижняя граница доверительного интервала доли лайков.

    Один лайк из одного голоса не обгоняет 40 из 45: у первого интервал широкий.
    """
    n = likes + dislikes
    if n <= 0:
        return 0.0
    p = likes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return (centre - spread) / (1 + z * z / n)


def _published_entries(kind: str | None = None):
    qs = AbyssEntry.objects.filter(status=AbyssEntry.STATUS_PUBLISHED, kind__in=list(ABYSS_KINDS))
    if kind:
        qs = qs.filter(kind=kind)
    return list(qs.order_by('-published_at', '-pk'))


def _offers_by_entry(entries) -> dict[int, object]:
    """Предложения записей, по одному запросу на тип."""
    ids_by_kind: dict[str, list[int]] = {}
    for entry in entries:
        ids_by_kind.setdefault(entry.kind, []).append(entry.offer_id)
    offers = {}
    for key, ids in ids_by_kind.items():
        kind = get_kind(key)
        for offer in kind.model.objects.filter(pk__in=ids).select_related('user', 'user__profile'):
            offers[(key, offer.pk)] = offer
    return {entry.pk: offers.get((entry.kind, entry.offer_id)) for entry in entries}


def _reactions(task_group_ids) -> dict[int, tuple[int, int]]:
    from games.models import Like

    totals: dict[int, list[int]] = {}
    rows = (
        Like.manager.filter(task__task_group_id__in=task_group_ids, task__number='1')
        .values('task__task_group_id', 'value')
        .annotate(n=Count('id'))
    )
    for row in rows:
        pair = totals.setdefault(row['task__task_group_id'], [0, 0])
        if row['value'] > 0:
            pair[0] += row['n']
        elif row['value'] < 0:
            pair[1] += row['n']
    return {key: (pair[0], pair[1]) for key, pair in totals.items()}


def _solves(task_group_ids) -> dict[int, int]:
    from games.models import PlayerCompletedGame

    rows = (
        PlayerCompletedGame.objects.filter(task_group_id__in=task_group_ids)
        .exclude(result=PlayerCompletedGame.RESULT_FAILED)
        .values('task_group_id')
        .annotate(n=Count('id'))
    )
    return {row['task_group_id']: row['n'] for row in rows}


def _actor_progress(task_group_ids, *, user=None, anon_key=None) -> tuple[set[int], set[int]]:
    """Task groups this actor finished and started (личная игра, без команды)."""
    from games.models import PlayerCompletedGame, PlayerStartedGame

    if user is not None:
        actor = {'user': user}
    elif anon_key:
        actor = {'anon_key': anon_key}
    else:
        return set(), set()
    finished = set(
        PlayerCompletedGame.objects.filter(task_group_id__in=task_group_ids, **actor)
        .values_list('task_group_id', flat=True)
    )
    started = set(
        PlayerStartedGame.objects.filter(task_group_id__in=task_group_ids, **actor)
        .values_list('task_group_id', flat=True)
    )
    return finished, started


def build_rows(entries, *, user=None, anon_key=None) -> list[AbyssRow]:
    if not entries:
        return []
    offers = _offers_by_entry(entries)
    group_ids = [entry.task_group_id for entry in entries]
    reactions = _reactions(group_ids)
    solves = _solves(group_ids)
    finished, started = _actor_progress(group_ids, user=user, anon_key=anon_key)
    rows = []
    for entry in entries:
        offer = offers.get(entry.pk)
        kind = get_kind(entry.kind)
        if offer is None or kind is None:
            continue
        likes, dislikes = reactions.get(entry.task_group_id, (0, 0))
        rows.append(AbyssRow(
            entry_id=entry.pk,
            kind=kind.key,
            kind_label=kind.label,
            ph_icon=kind.ph_icon,
            title=kind.title(offer),
            author=author_name(offer),
            play_url=kind.play_url(offer),
            published_at=entry.published_at,
            likes=likes,
            dislikes=dislikes,
            solves=solves.get(entry.task_group_id, 0),
            is_solved=entry.task_group_id in finished,
            is_started=entry.task_group_id in started,
            score=wilson_lower_bound(likes, dislikes),
        ))
    return rows


def sort_rows(rows: list[AbyssRow], sort: str) -> list[AbyssRow]:
    """«Новые» — по дате; «Лучшие» — по Уилсону, при равенстве новее выше."""
    rows = sorted(rows, key=lambda row: (row.published_at is not None, row.published_at), reverse=True)
    if sort == SORT_BEST:
        rows.sort(key=lambda row: (row.score, row.likes), reverse=True)
    return rows


def kind_chips(selected: str | None) -> list[dict]:
    """Чипы типов со счётчиками; тип без опубликованных заданий не показываем."""
    counts = dict(
        AbyssEntry.objects.filter(status=AbyssEntry.STATUS_PUBLISHED)
        .values_list('kind')
        .annotate(n=Count('id'))
    )
    chips = []
    for key, kind in ABYSS_KINDS.items():
        if counts.get(key):
            chips.append({
                'key': key, 'label': kind.plural, 'ph_icon': kind.ph_icon,
                'count': counts[key], 'selected': key == selected,
            })
    return chips


def catalog(*, kind: str | None = None, sort: str = SORT_BEST, hide_solved: bool = False,
            user=None, anon_key=None) -> dict:
    if kind not in ABYSS_KINDS:
        kind = None
    if sort not in SORTS:
        sort = SORT_BEST
    rows = sort_rows(build_rows(_published_entries(kind), user=user, anon_key=anon_key), sort)
    solved_hidden = 0
    if hide_solved:
        solved_hidden = sum(1 for row in rows if row.is_solved)
        rows = [row for row in rows if not row.is_solved]
    return {
        'rows': rows,
        'chips': kind_chips(kind),
        'kind': kind,
        'sort': sort,
        'hide_solved': hide_solved,
        'solved_hidden': solved_hidden,
    }


def hub_teaser(*, user=None, anon_key=None, size: int = HUB_TEASER_SIZE) -> list[AbyssRow]:
    """Строки для главной: лучшие нерешённые и одно самое свежее нерешённое."""
    rows = [row for row in build_rows(_published_entries(), user=user, anon_key=anon_key) if not row.is_solved]
    if not rows:
        return []
    best = sort_rows(rows, SORT_BEST)
    newest = sort_rows(rows, SORT_NEW)[0]
    picked = [row for row in best if row.entry_id != newest.entry_id][:size - 1]
    picked.append(newest)
    return picked[:size]
