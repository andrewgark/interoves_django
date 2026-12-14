"""Публичное имя задания из Бездны: «Лесенка №Б-7» и адрес /abyss/ladder/b-7/.

Хэш предложения — ссылка автора, и знает его только автор. Как только задание
вышло в Бездне и получило номер, страница задания и карточка после ответа
строят ссылки («Поделиться», название) только от номера, где бы задание ни
открыли: по номеру или по хэшу автора.
"""

from __future__ import annotations

import re

from games.abyss.kinds import ABYSS_KINDS, get_kind
from games.abyss.models import AbyssEntry

# Номер в адресе: /abyss/ladder/b-7/.
SEGMENT_RE = re.compile(r'^b-([1-9][0-9]{0,8})$')
# Задание с номером, которое игроки могут открыть по нему.
OPEN_STATUSES = (AbyssEntry.STATUS_PUBLISHED, AbyssEntry.STATUS_HELD)


def mark_via_number(request, entry) -> None:
    """Страница открыта по номеру: её запросы (ходы, таймер) идут на номерные адреса."""
    request.abyss_numbered_entry = entry


def via_number(request, entry) -> bool:
    """Открыто по номеру, а не по хэшу автора (тогда запросы идут по хэшу, как всегда)."""
    marked = getattr(request, 'abyss_numbered_entry', None)
    return marked is not None and entry is not None and marked.pk == entry.pk


def segment(entry) -> str:
    return 'b-{}'.format(entry.number)


def title(entry) -> str:
    """«Лесенка №Б-7»."""
    kind = get_kind(entry.kind)
    return '{} №{}'.format(kind.label if kind else 'Задание', entry.label)


def numbered_entry(kind_key: str, offer_id) -> AbyssEntry | None:
    if kind_key not in ABYSS_KINDS or not offer_id:
        return None
    return AbyssEntry.objects.filter(
        kind=kind_key, offer_id=offer_id, number__isnull=False, status__in=OPEN_STATUSES,
    ).first()


def numbered_entry_for_task_group(task_group_id) -> AbyssEntry | None:
    if not task_group_id:
        return None
    return AbyssEntry.objects.filter(
        task_group_id=task_group_id, number__isnull=False, status__in=OPEN_STATUSES,
    ).first()


def entry_by_number(kind_key: str, number: int) -> AbyssEntry | None:
    return AbyssEntry.objects.filter(kind=kind_key, number=number).first()
