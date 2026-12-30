"""Общие операции с расписанием (GameTaskGroup слоты)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, TypeVar

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from games.models import Game, GameTaskGroup, Task, TaskGroup

RowT = TypeVar('RowT')


class ScheduleLinkError(Exception):
    """Ошибка удаления/перенумерации слота."""


def _sync_difficulty_schedule_after_commit(game_id, placement_ids):
    from games.daily.difficulty.core import SUPPORTED_GAME_IDS, ensure_daily_difficulty_row

    if game_id not in SUPPORTED_GAME_IDS:
        return
    placements = GameTaskGroup.objects.filter(
        game_id=game_id,
        pk__in=placement_ids,
    ).exclude(GameTaskGroup.random_game_link_q()).select_related('game', 'task_group')
    for placement in placements:
        ensure_daily_difficulty_row(placement)


def save_publish_start_date(game, tag_key, date_iso, *, error_cls, require_monday=False):
    """Persist a schedule's first publication date at Moscow midnight."""
    try:
        publish_date = date.fromisoformat(str(date_iso).strip()[:10])
    except ValueError as exc:
        raise error_cls('Некорректная дата publish_start') from exc
    if require_monday and publish_date.weekday() != 0:
        raise error_cls('Дата №1 должна быть понедельником')
    tags = dict(game.tags or {})
    tags[tag_key] = '{}T00:00:00+03:00'.format(publish_date.isoformat())
    game.tags = tags
    game.save(update_fields=['tags'])
    return publish_date.isoformat()


@dataclass(frozen=True)
class SlotTitles:
    """Имя слота и метка его группы, которые следуют за публичным номером.

    ``name`` — шаблон автоматического имени («Лесенка #{n}»), ``label`` —
    метки группы («ladder:{n}»). У Лесенок, Салатиков, Алфавиток и Цензурок
    имя — только номер выпуска и всегда следует за ним. ``keep_custom_names``
    — для игр, где имя — содержание (Задания недели берут его из источника,
    у Адвента своё название дня): заданное руками имя сохраняется, пустое и
    автоматическое следует за номером.
    """

    name: str
    label: str
    keep_custom_names: bool = False

    def auto_name(self, number: int) -> str:
        return self.name.format(n=number)

    def is_auto_name(self, name: str | None) -> bool:
        if not (name or '').strip():
            return True
        pattern = re.escape(self.name).replace(re.escape('{n}'), r'\d+')
        return bool(re.fullmatch(pattern, name.strip()))

    def apply(self, link: GameTaskGroup, number: int) -> TaskGroup | None:
        """Обновить имя в памяти; вернуть группу, если её метку надо сохранить."""
        if not self.keep_custom_names or self.is_auto_name(link.name):
            link.name = self.auto_name(number)
        task_group = link.task_group
        label = self.label.format(n=number)
        if task_group is None or task_group.label == label:
            return None
        task_group.label = label
        return task_group

    def sync_link(self, link: GameTaskGroup, number: int) -> None:
        """Для shift_links: имя сохранит вызывающий, метку — здесь."""
        task_group = self.apply(link, number)
        if task_group is not None:
            task_group.save(update_fields=['label'])

    def sync_links(self, links: list[GameTaskGroup], numbers: list[int]) -> None:
        groups = [group for group in (self.apply(link, n) for link, n in zip(links, numbers)) if group]
        if groups:
            TaskGroup.objects.bulk_update(groups, ['label'])

    def renumber(self, ordered_links: list[GameTaskGroup]) -> None:
        renumber_links(ordered_links, sync_links=self.sync_links)


def _renumber_deferred_links(game: Game) -> list[GameTaskGroup]:
    """Keep the independent deferred queue compact and in stable order."""
    links = list(
        GameTaskGroup.objects.filter(game=game, is_deferred=True)
        .select_related('task_group')
    )
    links.sort(
        key=lambda row: (
            int(row.deferred_number)
            if str(row.deferred_number).isdigit() else 10**9,
            row.pk,
        )
    )
    changed = []
    for index, deferred_link in enumerate(links, start=1):
        new_number = str(index)
        if deferred_link.deferred_number != new_number:
            deferred_link.deferred_number = new_number
            changed.append(deferred_link)
    if changed:
        GameTaskGroup.objects.bulk_update(changed, ['deferred_number'])
    return links


def effective_schedule_number(link: GameTaskGroup) -> int | None:
    """Return the public number, including for a deferred schedule slot."""
    raw = link.deferred_number if link.is_deferred else link.number
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def build_schedule_page_context(
    rows: list[RowT],
    *,
    title: str,
    prefix: str,
    list_label: str,
    publish_start: str | None,
    today_number: int | None = None,
) -> dict:
    """Нормализованный контекст общего шаблона ежедневного расписания."""
    scheduled_rows = [row for row in rows if not getattr(row, 'is_deferred', False)]
    published_count = sum(
        1 for row in scheduled_rows if getattr(row, 'is_published', False)
    )
    if today_number is None:
        today_number = next(
            (
                getattr(row, 'number')
                for row in scheduled_rows
                if getattr(row, 'is_today', False)
            ),
            None,
        )
    return {
        'schedule_title': title,
        'schedule_prefix': prefix,
        'schedule_list_label': list_label,
        'schedule_count': len(scheduled_rows),
        'publish_start': publish_start,
        'published_count': published_count,
        'future_count': len(scheduled_rows) - published_count,
        'deferred_count': len(rows) - len(scheduled_rows),
        'today_number': today_number,
    }


@transaction.atomic
def defer_future_slot(*, game, link_id, is_number_published, renumber_links,
                      list_rows, error_cls, not_found_msg, published_msg,
                      now=None):
    game = Game.objects.select_for_update().get(pk=game.pk)
    link = GameTaskGroup.objects.filter(game=game, pk=link_id).select_related('task_group').first()
    if link is None:
        raise error_cls(not_found_msg)
    if link.is_deferred:
        raise error_cls('Слот уже находится в отложенных')
    try:
        number = int(link.number)
    except (TypeError, ValueError) as exc:
        raise error_cls('Некорректный номер слота') from exc
    if is_number_published(game, number, now):
        raise error_cls(published_msg.format(number=number))
    deferred = _renumber_deferred_links(game)
    link.deferred_number = str(len(deferred) + 1)
    # Free the old numeric slot before renumbering the remaining links.
    link.number = str(max(
        [int(item.number) for item in GameTaskGroup.objects.filter(game=game)
         if str(item.number).lstrip('-').isdigit()], default=0
    ) + 10000)
    link.is_deferred = True
    link.save(update_fields=['is_deferred', 'deferred_number', 'number'])
    active = list(GameTaskGroup.sorted_links(
        GameTaskGroup.objects.filter(game=game, is_deferred=False).select_related('task_group'),
    ))
    if active:
        renumber_links(active)
    return list_rows(now=now)


@transaction.atomic
def restore_deferred_slot(*, game, link_id, renumber_links, list_rows, error_cls,
                          not_found_msg, now=None):
    game = Game.objects.select_for_update().get(pk=game.pk)
    link = GameTaskGroup.objects.filter(game=game, pk=link_id).select_related('task_group').first()
    if link is None or not link.is_deferred:
        raise error_cls(not_found_msg)
    link.is_deferred = False
    link.deferred_number = ''
    link.save(update_fields=['is_deferred', 'deferred_number'])
    active = list(GameTaskGroup.sorted_links(
        GameTaskGroup.objects.filter(game=game, is_deferred=False).select_related('task_group'),
    ))
    renumber_links(active)
    _renumber_deferred_links(game)
    return list_rows(now=now)


def assert_future_only_order(
    ordered_link_ids: list[int],
    rows: list[RowT],
    *,
    error_cls: type[Exception] = ScheduleLinkError,
    published_msg: str = 'Нельзя менять порядок уже вышедших выпусков (№1–{number}). '
    'Переставляйте только будущие.',
) -> None:
    """Зафиксировать опубликованный префикс общего ежедневного расписания."""
    locked = [row for row in rows if getattr(row, 'is_published', False)]
    if not locked:
        return
    locked_ids = [getattr(row, 'link_id') for row in locked]
    if ordered_link_ids[:len(locked_ids)] != locked_ids:
        raise error_cls(published_msg.format(number=getattr(locked[-1], 'number')))


def last_published_number(rows) -> int:
    """Наибольший публичный № среди вышедших выпусков; 0, если их нет."""
    return max((getattr(row, 'number') for row in rows if getattr(row, 'is_published', False)), default=0)


def publish_start_iso(start) -> str | None:
    """Дата №1 из datetime публикации — YYYY-MM-DD для поля консоли."""
    return start.date().isoformat() if start else None


@transaction.atomic
def reorder_schedule(
    *,
    game: Game,
    ordered_link_ids: list[int],
    list_rows: Callable[..., list[RowT]],
    renumber_links: Callable[[list[GameTaskGroup]], None],
    error_cls: type[Exception],
    now: datetime | None = None,
) -> list[RowT]:
    """Выставить публичные номера 1..N в порядке ``ordered_link_ids``.

    В порядке — все слоты расписания (без отложенных и случайных партий без
    номера). Вышедшие должны остаться префиксом в прежнем порядке.
    """
    if not ordered_link_ids:
        raise error_cls('Пустой порядок')
    if len(set(ordered_link_ids)) != len(ordered_link_ids):
        raise error_cls('Повторяющиеся id в порядке')
    links = (
        GameTaskGroup.objects.select_for_update()
        .filter(game=game, is_deferred=False)
        .select_related('task_group')
    )
    by_id = {link.pk: link for link in links if effective_schedule_number(link) is not None}
    if set(ordered_link_ids) != set(by_id):
        raise error_cls('Расписание изменилось, обновите страницу и повторите')
    assert_future_only_order(ordered_link_ids, list_rows(now=now), error_cls=error_cls)
    renumber_links([by_id[pk] for pk in ordered_link_ids])
    return list_rows(now=now)


def _free_number_base(occupied: set[str], count: int) -> int:
    """Первый диапазон из ``count`` номеров, которого нет среди занятых."""
    base = 10_000
    span = count + 10_000
    while any(str(base + offset) in occupied for offset in range(count)):
        base += span
    return base


def _occupied_numbers(game_ids: set) -> set[str]:
    return {
        str(number)
        for number in GameTaskGroup.objects.filter(
            game_id__in=game_ids,
        ).values_list('number', flat=True)
    }


def _park_rows_holding(links: list[GameTaskGroup], reserved_numbers: set[str]) -> None:
    """Увести чужие слоты той же игры с номеров, которые займёт эта операция.

    Отложенные выпуски остаются в игре и держат unique(game, number). Если их
    номер попадает в диапазон активного расписания, запись активных слотов
    падает с Duplicate entry — так было с Салатиками №75–81.
    """
    if not links or not reserved_numbers:
        return
    ids_by_game: dict = {}
    for link in links:
        ids_by_game.setdefault(link.game_id, set()).add(link.pk)
    for game_id, link_ids in ids_by_game.items():
        blockers = list(GameTaskGroup.objects.select_for_update().filter(
            game_id=game_id,
            number__in=reserved_numbers,
        ).exclude(pk__in=link_ids))
        if not blockers:
            continue
        blockers.sort(key=lambda row: GameTaskGroup.try_number_key(row.number) or ())
        occupied = _occupied_numbers({game_id})
        base = _free_number_base(occupied, len(blockers))
        for offset, blocker in enumerate(blockers):
            blocker.number = str(base + offset)
        GameTaskGroup.objects.bulk_update(blockers, ['number'])


@transaction.atomic
def _assign_numbers_without_collision(
    links: list[GameTaskGroup],
    new_numbers: list[int],
    *,
    sync_link: Callable[[GameTaskGroup, int], None] | None,
    sync_links: Callable[[list[GameTaskGroup], list[int]], None] | None,
) -> None:
    changed_number_links = [
        link for link, new_number in zip(links, new_numbers)
        if str(link.number) != str(new_number)
    ]
    _park_rows_holding(links, {str(number) for number in new_numbers})
    temp_base = _free_number_base(_occupied_numbers({link.game_id for link in links}), len(links))
    for offset, link in enumerate(links):
        link.number = str(temp_base + offset)
    if sync_links is not None:
        sync_links(links, new_numbers)
    elif sync_link is not None:
        for link, new_num in zip(links, new_numbers):
            sync_link(link, new_num)
    GameTaskGroup.objects.bulk_update(links, ['number', 'name'])
    for link, new_num in zip(links, new_numbers):
        link.number = str(new_num)
    # All target numbers are free now: changed links were parked above and
    # deferred blockers were parked by _park_rows_holding.  The final bulk
    # UPDATE is therefore safe even though MySQL checks the unique index while
    # applying each row of a multi-row UPDATE.
    GameTaskGroup.objects.bulk_update(links, ['number'])
    # bulk_update bypasses model signals, so invalidate the aggregate calendar
    # after the enclosing schedule transaction commits.
    from games.results.standings.aggregate_leaderboard import invalidate_monthly_release_index
    for game_id in {link.game_id for link in links}:
        invalidate_monthly_release_index(game_id)

    if changed_number_links:
        from games.models import DailyResultProjectionState

        changed_links_by_game = {}
        for link in changed_number_links:
            changed_links_by_game.setdefault(link.game_id, []).append(link)
        for game_id, changed_links in changed_links_by_game.items():
            task_group_ids = {link.task_group_id for link in changed_links}
            DailyResultProjectionState.objects.filter(
                game_id=game_id,
                game__project_id='sections',
                task_group_id__in=task_group_ids,
            ).update(
                source_revision=F('source_revision') + 1,
                is_valid=False,
                full_refresh_required=True,
                completed_at=timezone.now(),
            )
            transaction.on_commit(
                lambda value=game_id, placement_ids=tuple(link.pk for link in changed_links):
                _sync_difficulty_schedule_after_commit(value, placement_ids),
                robust=True,
            )


def renumber_links(
    ordered_links: list[GameTaskGroup],
    *,
    sync_link: Callable[[GameTaskGroup, int], None] | None = None,
    sync_links: Callable[[list[GameTaskGroup], list[int]], None] | None = None,
) -> None:
    """Двухфазно выставить номера 1..N, не меняя стабильные link id.

    Первая фаза уводит все номера во временный свободный диапазон, чтобы не
    нарушить unique(game, number). ``sync_link`` синхронизирует доменные
    названия/labels с будущим публичным номером.
    """
    if sync_link is not None and sync_links is not None:
        raise ValueError('Укажите только sync_link или sync_links')
    if not ordered_links:
        return
    new_numbers = [index + 1 for index in range(len(ordered_links))]
    old_names = {link.pk: link.name for link in ordered_links}
    if sync_links is not None:
        sync_links(ordered_links, new_numbers)
    elif sync_link is not None:
        for link, new_number in zip(ordered_links, new_numbers):
            sync_link(link, new_number)
    changed = [
        (link, new_number)
        for link, new_number in zip(ordered_links, new_numbers)
        if str(link.number) != str(new_number)
        or link.name != old_names[link.pk]
    ]
    if not changed:
        return
    changed_links = [link for link, _new_number in changed]
    changed_numbers = [new_number for _link, new_number in changed]
    _assign_numbers_without_collision(
        changed_links,
        changed_numbers,
        sync_link=None,
        sync_links=None,
    )


def shift_links(
    links: list[GameTaskGroup],
    new_numbers: list[int],
    *,
    sync_link: Callable[[GameTaskGroup, int], None] | None = None,
    sync_links: Callable[[list[GameTaskGroup], list[int]], None] | None = None,
) -> None:
    """Пакетно сдвинуть номера выбранных ссылок с сохранением unique-ограничения."""
    if len(links) != len(new_numbers):
        raise ValueError('Количество ссылок и новых номеров не совпадает')
    if sync_link is not None and sync_links is not None:
        raise ValueError('Укажите только sync_link или sync_links')
    if not links:
        return
    _assign_numbers_without_collision(
        links,
        new_numbers,
        sync_link=sync_link,
        sync_links=sync_links,
    )


def cascade_delete_link(link: GameTaskGroup) -> None:
    """Удалить связку GameTaskGroup → TaskGroup → Task.

    Если TaskGroup — авторское предложение (Лесенка, Салатик, Алфавитка),
    удаляем только слот расписания: Task/посылки/лайки и сам offer сохраняем.
    """
    tg_id = link.task_group_id
    from games.models import CrypticOffer, PoroshokOffer

    # These offers keep their own text: back to the editors' queue.
    for own_text_model in (CrypticOffer, PoroshokOffer):
        own_text_model.objects.filter(accepted_link=link, status=own_text_model.STATUS_ACCEPTED).update(
            accepted_link=None, status=own_text_model.STATUS_SENT, updated_at=timezone.now(),
        )
    link.delete()
    if not tg_id:
        return
    from games.models import AlphabettyOffer, LadderOffer, WordSaladOffer
    for offer_model in (LadderOffer, WordSaladOffer, AlphabettyOffer):
        offer = offer_model.objects.filter(task_group_id=tg_id).first()
        if offer is None:
            continue
        # Отвязать от расписания, вернуть в «отправлена» для повторного accept.
        offer.accepted_link = None
        if offer.status == offer_model.STATUS_ACCEPTED:
            offer.status = offer_model.STATUS_SENT
            if not offer.sent_at:
                offer.sent_at = timezone.now()
        offer.save(update_fields=['accepted_link', 'status', 'sent_at', 'updated_at'])
        return
    Task.objects.filter(task_group_id=tg_id).delete()
    TaskGroup.objects.filter(pk=tg_id).delete()


@transaction.atomic
def delete_future_slot(
    *,
    game: Game,
    link_id: int,
    is_number_published: Callable[[Game, int, datetime | None], bool],
    renumber_links: Callable[[list[GameTaskGroup]], None],
    list_rows: Callable[..., list[RowT]],
    error_cls: type[Exception] = ScheduleLinkError,
    not_found_msg: str = 'Слот не найден',
    published_msg: str = 'Нельзя удалять уже вышедшие',
    now: datetime | None = None,
) -> list[RowT]:
    """Удалить будущий слот и перенумеровать оставшиеся."""
    link = (
        GameTaskGroup.objects.filter(game=game, pk=link_id)
        .select_related('task_group')
        .first()
    )
    if link is None:
        raise error_cls(not_found_msg)
    try:
        number = int(link.number)
    except (TypeError, ValueError) as exc:
        raise error_cls('Некорректный номер слота') from exc
    if is_number_published(game, number, now):
        raise error_cls(published_msg.format(number=number))

    remaining = [
        row
        for row in GameTaskGroup.sorted_links(
            GameTaskGroup.objects.filter(game=game).select_related('task_group'),
            reverse=False,
        )
        if row.pk != link_id
    ]
    was_deferred = link.is_deferred
    cascade_delete_link(link)
    if remaining:
        renumber_links(remaining)
    if was_deferred:
        _renumber_deferred_links(game)
    return list_rows(now=now)


def withdraw_offer_slot(link, *, is_number_published, delete_slot, error_cls, published_msg, now=None) -> bool:
    """Снять с расписания ещё не вышедший слот предложения, ушедшего на доработку.

    Будущие выпуски после него сдвигаются на один день раньше. Вышедший выпуск
    на доработку не отправить: он остаётся принятым, иначе у него разом номер
    в архиве и вкладка «Отправленные»/«На доработке». Возвращает True, если
    слот удалён.
    """
    if link is None:
        return False
    # The caller's link may carry a stale cached Game (publish start in tags).
    link = GameTaskGroup.objects.select_related('game').filter(pk=link.pk).first()
    if link is None:
        return False
    if not link.is_deferred:
        number = effective_schedule_number(link)
        if number is None:
            return False
        if is_number_published(link.game, number, now):
            raise error_cls(published_msg.format(number=number))
    delete_slot(link.pk, now=now)
    return True
