"""Каталог Бездны: строки для /abyss/, карточки на главной и «Следующего из Бездны».

Общая часть (задания, рейтинг, число решивших) одна на всех и кешируется на
пару минут: карточка Бездны стоит на главной, самой частой странице. На
каждый запрос считается только прогресс посетителя. Публикация, снятие и
скрытие сбрасывают кеш (``invalidate_catalog``); новые лайки и решения
появляются в рейтинге с задержкой до ``ABYSS_CATALOG_CACHE_SECONDS``.

Голос в рейтинге — лайк или дизлайк игрока (залогиненного или анонима), который
закончил задание (решил или сдался) и не является его автором. Решения автора тоже
не считаются. Показываем же те же числа, что на странице задания (все лайки),
иначе стрелки в каталоге расходятся со стрелками в задании; отобранные голоса
(``rated_likes``/``rated_dislikes``) идут только в порядок «Лучшие» и в «тонет».

Задание «тонет», когда голосов набралось ``SINK_MIN_VOTES``, а даже
оптимистичная оценка доли лайков (верхняя граница Уилсона) ниже
``SINK_BELOW``: его нет в списках, на главной и в «Следующем», но ссылка
работает. Каталог показывает их по ссылке «утонувшие».

«Глубина»: при ``ABYSS_FREE_DAYS`` задания старше стольких дней в каталоге
открыты только клубу. Остальным они видны под чертой «Глубже — для клуба»
с замком, не попадают на главную и в «Следующее». Прямая ссылка работает
всегда, свои задания автор видит всегда.
"""

from __future__ import annotations

import dataclasses
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count
from django.utils import timezone

from games.abyss.kinds import ABYSS_KINDS, author_name, get_kind
from games.abyss.models import AbyssEntry
from games.task_group.likes_meta import like_percent, like_totals_by_task_group_id

SORT_BEST = 'best'
SORT_NEW = 'new'
SORTS = (SORT_BEST, SORT_NEW)
HUB_TEASER_SIZE = 5
# Главная: столько самых новых нерешённых, остальное — случайные из лучших нерешённых.
HUB_TEASER_NEWEST = 3
HUB_TEASER_BEST_POOL = 6
# «Новое» — задание, вышедшее за последние полтора дня (от голосов не зависит).
NEW_HOURS = 36
# Пока заданий меньше, порядок «Лучшие» и ссылка на конструктор вверху не нужны.
FEW_ROWS = 10
SINK_MIN_VOTES = 8
SINK_BELOW = 0.3
# Односторонние 95%: 8 дизлайков из 8 топят (граница 0.25), 1 лайк из 8 — нет (0.41).
SINK_Z = 1.64
# Долю решивших (в подсказке) показываем, когда начавших хватает.
MIN_STARTS_FOR_RATE = 5
CACHE_KEY = 'abyss:catalog-rows:v7'


@dataclass
class AbyssRow:
    entry_id: int
    offer_id: int
    kind: str
    kind_label: str
    ph_icon: str
    title: str
    author: str
    author_id: int
    play_url: str
    published_at: datetime | None
    likes: int = 0  # как на странице задания: все голоса
    dislikes: int = 0
    rated_likes: int = 0  # для рейтинга: закончившие игроки, без автора
    rated_dislikes: int = 0
    solves: int = 0
    starts: int = 0
    is_solved: bool = False
    is_started: bool = False
    score: float = 0.0
    task_group_id: int = 0
    is_deep: bool = False  # в «глубине», а посетитель не в клубе
    author_url: str = ''  # профиль автора, если посетителю его страница открыта (with_author_urls)
    number: int | None = None  # «Б-7»
    answers: tuple[str, ...] = ()  # ответы решённого, как в архиве ежедневных
    difficulty_payload: dict = dataclasses.field(default_factory=dict)  # games.abyss.difficulty

    @property
    def label(self) -> str:
        return 'Б-{}'.format(self.number) if self.number else ''

    @property
    def difficulty(self) -> dict | None:
        """Значок сложности, как у ежедневных; строится при показе (язык страницы)."""
        from games.abyss.difficulty import public_context

        return public_context(self.difficulty_payload)

    @property
    def is_new(self) -> bool:
        return self.published_at is not None and timezone.now() - self.published_at < timedelta(hours=NEW_HOURS)

    @property
    def votes(self) -> int:
        return self.likes + self.dislikes

    @property
    def like_percent(self) -> int | None:
        return like_percent(self.likes, self.dislikes)

    @property
    def solve_starts(self) -> int:
        """Начавшие для «решили N из M»: у старых записей решение бывает без начала."""
        return max(self.starts, self.solves)

    @property
    def solve_percent(self) -> int | None:
        """Доля решивших среди начавших (решения без начала — у старых записей — не в плюс)."""
        if self.starts < MIN_STARTS_FOR_RATE:
            return None
        return min(100, round(100 * self.solves / self.starts))

    @property
    def is_sunk(self) -> bool:
        return (
            self.rated_likes + self.rated_dislikes >= SINK_MIN_VOTES
            and wilson_upper_bound(self.rated_likes, self.rated_dislikes, z=SINK_Z) < SINK_BELOW
        )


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


def best_score(likes: int, dislikes: int) -> float:
    """Ключ «Лучших»: Уилсон с одним воображаемым лайком и одним дизлайком.

    Без них задание без голосов получало 0 и стояло ниже задания с одним
    лайком на пять дизлайков. Теперь новое (≈0.09) выше явно неудачных
    (1 лайк на 5 дизлайков — ≈0.07), но ниже понравившихся (3 из 3 — ≈0.38).
    """
    return wilson_lower_bound(likes + 1, dislikes + 1)


def wilson_upper_bound(likes: int, dislikes: int, z: float = 1.96) -> float:
    """Верхняя граница того же интервала: «даже в лучшем случае не больше»."""
    n = likes + dislikes
    if n <= 0:
        return 1.0
    p = likes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return (centre + spread) / (1 + z * z / n)


def invalidate_catalog() -> None:
    cache.delete(CACHE_KEY)


def _published_entries():
    return list(
        AbyssEntry.objects.filter(status=AbyssEntry.STATUS_PUBLISHED, kind__in=list(ABYSS_KINDS))
        .order_by('-published_at', '-pk')
    )


def _offers_by_entry(entries) -> dict[int, object]:
    """Предложения записей, по одному запросу на тип."""
    ids_by_kind: dict[str, list[int]] = {}
    for entry in entries:
        ids_by_kind.setdefault(entry.kind, []).append(entry.offer_id)
    offers = {}
    for key, ids in ids_by_kind.items():
        kind = get_kind(key)
        queryset = (
            kind.model.objects.filter(pk__in=ids)
            .select_related('user', 'user__profile', *kind.related)
            .prefetch_related(*kind.prefetch)
        )
        for offer in queryset:
            offers[(key, offer.pk)] = offer
    return {entry.pk: offers.get((entry.kind, entry.offer_id)) for entry in entries}


def _finishers(task_group_ids) -> set[tuple[int, str, object]]:
    """Кто закончил задание лично (решил или сдался): (task_group_id, 'user', id) и (…, 'anon', ключ)."""
    from django.db.models import Q

    from games.models import PlayerCompletedGame

    rows = PlayerCompletedGame.objects.filter(
        Q(user__isnull=False) | Q(anon_key__isnull=False), task_group_id__in=task_group_ids,
    ).values_list('task_group_id', 'user_id', 'anon_key')
    out = set()
    for group_id, user_id, anon_key in rows:
        if user_id is not None:
            out.add((group_id, 'user', user_id))
        elif anon_key:
            out.add((group_id, 'anon', anon_key))
    return out


def _reactions(entries, finishers) -> dict[int, tuple[int, int]]:
    """Голоса по task_group: только закончившие задание игроки и анонимы, без автора."""
    from django.db.models import Q

    from games.models import Like

    authors = {entry.task_group_id: entry.author_id for entry in entries}
    totals: dict[int, list[int]] = {}
    rows = Like.manager.filter(
        Q(user__isnull=False) | Q(anon_key__isnull=False),
        task__task_group_id__in=list(authors), task__number='1',
    ).values_list('task__task_group_id', 'user_id', 'anon_key', 'value')
    for group_id, user_id, anon_key, value in rows:
        if user_id is not None:
            if user_id == authors[group_id] or (group_id, 'user', user_id) not in finishers:
                continue
        elif not anon_key or (group_id, 'anon', anon_key) not in finishers:
            continue
        pair = totals.setdefault(group_id, [0, 0])
        if value > 0:
            pair[0] += 1
        elif value < 0:
            pair[1] += 1
    return {key: (pair[0], pair[1]) for key, pair in totals.items()}


def _solves(entries) -> dict[int, int]:
    """Решившие (не сдавшиеся), без автора; команды и анонимы тоже считаются."""
    from games.models import PlayerCompletedGame

    counts: dict[int, int] = {}
    for entry in entries:
        counts[entry.task_group_id] = 0
    rows = (
        PlayerCompletedGame.objects.filter(task_group_id__in=list(counts))
        .exclude(result=PlayerCompletedGame.RESULT_FAILED)
        .values('task_group_id', 'user_id')
        .annotate(n=Count('id'))
    )
    authors = {entry.task_group_id: entry.author_id for entry in entries}
    for row in rows:
        if row['user_id'] is not None and row['user_id'] == authors.get(row['task_group_id']):
            continue
        counts[row['task_group_id']] += row['n']
    return counts


def _starts(entries) -> dict[int, int]:
    """Начавшие (игроки, команды, анонимы), без автора."""
    from games.models import PlayerStartedGame

    authors = {entry.task_group_id: entry.author_id for entry in entries}
    counts = dict.fromkeys(authors, 0)
    rows = (
        PlayerStartedGame.objects.filter(task_group_id__in=list(authors))
        .values('task_group_id', 'user_id')
        .annotate(n=Count('id'))
    )
    for row in rows:
        if row['user_id'] is not None and row['user_id'] == authors.get(row['task_group_id']):
            continue
        counts[row['task_group_id']] += row['n']
    return counts


def _build_shared_rows() -> list[AbyssRow]:
    entries = _published_entries()
    if not entries:
        return []
    offers = _offers_by_entry(entries)
    group_ids = [entry.task_group_id for entry in entries]
    reactions = _reactions(entries, _finishers(group_ids))
    shown = like_totals_by_task_group_id(group_ids)
    solves = _solves(entries)
    starts = _starts(entries)
    rows = []
    for entry in entries:
        offer = offers.get(entry.pk)
        kind = get_kind(entry.kind)
        if offer is None or kind is None:
            continue
        likes, dislikes = reactions.get(entry.task_group_id, (0, 0))
        totals = shown.get(entry.task_group_id, {})
        rows.append(AbyssRow(
            entry_id=entry.pk,
            offer_id=entry.offer_id,
            kind=kind.key,
            kind_label=kind.label,
            ph_icon=kind.ph_icon,
            title=kind.title(offer),
            author=author_name(offer),
            author_id=entry.author_id,
            # Публичный адрес — номер; хэш знает только автор.
            play_url=entry.path if entry.number else kind.play_url(offer),
            number=entry.number,
            published_at=entry.published_at,
            likes=totals.get('likes', 0),
            dislikes=totals.get('dislikes', 0),
            rated_likes=likes,
            rated_dislikes=dislikes,
            solves=solves.get(entry.task_group_id, 0),
            starts=starts.get(entry.task_group_id, 0),
            score=best_score(likes, dislikes),
            task_group_id=entry.task_group_id,
            difficulty_payload=_badge_payload(entry.difficulty),
        ))
    return rows


def _badge_payload(payload) -> dict:
    """Из расчёта сложности — только то, что нужно значку: кеш каталога не раздувается."""
    payload = payload or {}
    if not payload.get('is_visible'):
        return {}
    return {key: payload.get(key) for key in ('is_visible', 'stars', 'is_preliminary', 'n')}


def shared_rows() -> list[AbyssRow]:
    seconds = getattr(settings, 'ABYSS_CATALOG_CACHE_SECONDS', 120)
    if seconds <= 0:
        return _build_shared_rows()
    rows = cache.get(CACHE_KEY)
    if rows is None:
        rows = _build_shared_rows()
        cache.set(CACHE_KEY, rows, seconds)
    return rows


def latest_published_at():
    """Когда вышло самое свежее задание (для точки «новое» у пункта меню)."""
    rows = shared_rows()
    return max((row.published_at for row in rows if row.published_at is not None), default=None)


def _actor_progress(task_group_ids, *, user=None, anon_key=None) -> tuple[set[int], set[int]]:
    """Task groups this actor finished and started (личная игра, без команды)."""
    from games.models import PlayerCompletedGame, PlayerStartedGame

    if not task_group_ids:
        return set(), set()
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


def free_days() -> int:
    return max(0, int(getattr(settings, 'ABYSS_FREE_DAYS', 0) or 0))


def _deep_ids(rows, user) -> set[int]:
    """Записи в «глубине» для этого посетителя: старше ``free_days`` и не его, если он не в клубе."""
    days = free_days()
    if not days:
        return set()
    since = timezone.now() - timedelta(days=days)
    user_id = getattr(user, 'pk', None)
    deep = {
        row.entry_id for row in rows
        if row.published_at is not None and row.published_at < since and row.author_id != user_id
    }
    if deep:
        from games.club.access.archive import has_club_access

        if has_club_access(user):
            return set()
    return deep


def rows_for(*, user=None, anon_key=None) -> list[AbyssRow]:
    """Общие строки с прогрессом этого посетителя (копии: кеш не трогаем)."""
    rows = shared_rows()
    finished, started = _actor_progress([row.task_group_id for row in rows], user=user, anon_key=anon_key)
    deep = _deep_ids(rows, user)
    return [
        dataclasses.replace(
            row, is_solved=row.task_group_id in finished, is_started=row.task_group_id in started,
            is_deep=row.entry_id in deep,
        )
        for row in rows
    ]


def with_author_urls(rows: list[AbyssRow], viewer=None) -> list[AbyssRow]:
    """Ссылки на профили авторов: только для показанных строк и с учётом скрытых страниц."""
    from games.community.visibility import player_urls_for_users

    urls = player_urls_for_users({row.author_id for row in rows}, viewer=viewer)
    return [
        dataclasses.replace(row, author_url=urls[row.author_id]) if urls.get(row.author_id) else row
        for row in rows
    ]


def sort_rows(rows: list[AbyssRow], sort: str) -> list[AbyssRow]:
    """«Новые» — по дате; «Лучшие» — по Уилсону, при равенстве новее выше."""
    rows = sorted(rows, key=lambda row: (row.published_at is not None, row.published_at), reverse=True)
    if sort == SORT_BEST:
        rows.sort(key=lambda row: (row.score, row.rated_likes), reverse=True)
    return rows


def kind_chips(rows: list[AbyssRow], selected: str | None) -> list[dict]:
    """Чипы всех типов со счётчиками, в порядке игр на главной (пустой тип — с нулём)."""
    from games.abyss.kinds import keys_in_hub_order

    counts: dict[str, int] = {}
    for row in rows:
        counts[row.kind] = counts.get(row.kind, 0) + 1
    return [
        {
            'key': key, 'label': ABYSS_KINDS[key].plural, 'ph_icon': ABYSS_KINDS[key].ph_icon,
            'count': counts.get(key, 0), 'selected': key == selected,
        }
        for key in keys_in_hub_order()
    ]


def _with_answers(rows):
    """Ответы решённых заданий тех игр, чей архив их показывает (Алфавитка, Цензурка, Криптик)."""
    from games.daily.page.archive_answers import archive_answer_text, shows_archive_answers
    from games.models import Task

    ids = {
        row.task_group_id for row in rows
        if row.is_solved and row.task_group_id and shows_archive_answers(ABYSS_KINDS[row.kind].game_id)
    }
    if not ids:
        return rows
    answers: dict[int, list[str]] = {}
    for task in Task.objects.filter(task_group_id__in=ids).only('id', 'task_group_id', 'answer').order_by('id'):
        text = archive_answer_text(task)
        if text:
            answers.setdefault(task.task_group_id, []).append(text)
    return [
        dataclasses.replace(row, answers=tuple(answers[row.task_group_id])) if row.task_group_id in answers else row
        for row in rows
    ]


def catalog(*, kind: str | None = None, sort: str | None = SORT_BEST, hide_solved: bool = False,
            sunk: bool = False, user=None, anon_key=None) -> dict:
    """Строки каталога; ``sunk`` — только утонувшие вместо остальных.

    ``sort=None`` — порядок по умолчанию: «Новые», пока заданий мало, иначе «Лучшие».
    """
    if kind not in ABYSS_KINDS:
        kind = None
    every_row = rows_for(user=user, anon_key=anon_key)
    few = sum(1 for row in every_row if not row.is_sunk) < FEW_ROWS
    default_sort = SORT_NEW if few else SORT_BEST
    if sort not in SORTS:
        sort = default_sort
    sunk_count = sum(1 for row in every_row if row.is_sunk)
    everything = [row for row in every_row if row.is_sunk == sunk]
    rows = sort_rows([row for row in everything if kind is None or row.kind == kind], sort)
    solved_hidden = 0
    if hide_solved:
        solved_hidden = sum(1 for row in rows if row.is_solved)
        rows = [row for row in rows if not row.is_solved]
    # Глубина — под чертой, в том же порядке.
    deep_count = sum(1 for row in rows if row.is_deep)
    if deep_count:
        rows = [row for row in rows if not row.is_deep] + [row for row in rows if row.is_deep]
    rows = with_author_urls(_with_answers(rows), user)
    return {
        'rows': rows,
        'few': few,
        'default_sort': default_sort,
        'has_answers': any(row.answers for row in rows),
        'deep_count': deep_count,
        'free_days': free_days(),
        'new_hours': NEW_HOURS,
        'chips': kind_chips(everything, kind),
        'total': len(everything),
        'kind': kind,
        'sort': sort,
        'hide_solved': hide_solved,
        'solved_hidden': solved_hidden,
        'sunk': sunk,
        'sunk_count': sunk_count,
    }


def _open_for(rows, user):
    """Что предлагать посетителю: не решённое им и не его собственное."""
    user_id = getattr(user, 'pk', None)
    return [
        row for row in rows
        if not row.is_solved and not row.is_sunk and not row.is_deep
        and (user_id is None or row.author_id != user_id)
    ]


def hub_teaser(
    *, user=None, anon_key=None, size: int = HUB_TEASER_SIZE, now: datetime | None = None,
) -> list[AbyssRow]:
    """Строки для главной: случайные из лучших нерешённых сверху, самые свежие нерешённые снизу.

    Лучшие тянутся из верхних ``HUB_TEASER_BEST_POOL``, чтобы один и тот же человек не видел
    всё время одни и те же. Выбор стабилен в пределах часа (сид — посетитель и час), так что
    возврат на главную не перетасовывает строки.
    """
    rows = _open_for(rows_for(user=user, anon_key=anon_key), user)
    if not rows:
        return []
    newest = sort_rows(rows, SORT_NEW)[:min(HUB_TEASER_NEWEST, size)]
    newest_ids = {row.entry_id for row in newest}
    pool = [row for row in sort_rows(rows, SORT_BEST) if row.entry_id not in newest_ids]
    best_count = min(size - len(newest), len(pool))
    pool = pool[:max(HUB_TEASER_BEST_POOL, best_count)]
    picked = _hub_rng(user, anon_key, now).sample(range(len(pool)), best_count)
    best = [pool[index] for index in sorted(picked)]
    return with_author_urls(best + newest, user)


def _hub_rng(user, anon_key, now):
    actor = getattr(user, 'pk', None) or anon_key
    if not actor:
        return random.Random()
    hour = (now or timezone.now()).strftime('%Y%m%d%H')
    return random.Random('abyss-hub:{}:{}'.format(actor, hour))


def next_entry(current_entry_id: int, *, user=None, anon_key=None) -> AbyssRow | None:
    """«Следующее из Бездны»: лучшее нерешённое, сначала того же типа."""
    rows = rows_for(user=user, anon_key=anon_key)
    current = next((row for row in rows if row.entry_id == current_entry_id), None)
    candidates = sort_rows(
        [row for row in _open_for(rows, user) if row.entry_id != current_entry_id], SORT_BEST,
    )
    if current is not None:
        same_kind = [row for row in candidates if row.kind == current.kind]
        if same_kind:
            return same_kind[0]
    return candidates[0] if candidates else None
