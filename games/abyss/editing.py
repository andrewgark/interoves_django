"""Правка задания, которое уже в Бездне.

Автор правит его так же, как админ правит предложение в консоли:
``update_offer_content(..., allow_non_draft=True)``. Модуль предложений сам
проверяет новое содержимое целиком (у черновика неполное содержимое
сохраняется, у вышедшего задания — нет) и, если изменились ответы,
перепроверяет посылки всех игроков. Здесь — только кто и когда может так
править, что ещё запрещено (сетка вышедшего Салатика) и что обновить после правки.
"""

from __future__ import annotations

from games.abyss.kinds import get_kind
from games.abyss.models import AbyssEntry
from games.abyss.service import LIVE_STATUSES, OFFER_STATUS_ABYSS


def live_status_editable(kind, entry_status: str) -> bool:
    """Тип правится в Бездне, и запись ещё там: приглашена, ждёт проверки, вышла или придержана."""
    return kind is not None and kind.live_edit and entry_status in LIVE_STATUSES


def live_entry(kind_key: str, offer) -> AbyssEntry | None:
    """Запись в Бездне, если автор может править предложение, хотя оно уже не черновик.

    ``entry.published_at`` — задание уже выходило и его решали: у Салатика тогда
    не меняется сетка (``update_offer_content(keep_grid=True)``).
    """
    kind = get_kind(kind_key)
    if kind is None or not kind.live_edit or getattr(offer, 'status', None) != OFFER_STATUS_ABYSS:
        return None
    entry = AbyssEntry.objects.filter(kind=kind_key, offer_id=offer.pk).first()
    return entry if entry is not None and live_status_editable(kind, entry.status) else None


def live_edit_allowed(kind_key: str, offer) -> bool:
    return live_entry(kind_key, offer) is not None


def live_edited(kind_key: str, offer) -> None:
    """После правки: сбросить каталог и показать задание в админ-чате таким, каким оно стало.

    Название в каталоге могло поменяться (тема, подсказка, название лесенки).
    Модератор видит каждую правку: у задания на проверке или с жалобами карточка
    в чате — текст на момент отправки, и без новой он одобрил бы не то, что увидят
    игроки; а одобренное или приглашённое автор иначе мог бы поменять незаметно.
    """
    from games.abyss.catalog import invalidate_catalog
    from games.abyss.service import notify_admin_about_edit

    invalidate_catalog()
    entry = AbyssEntry.objects.filter(kind=kind_key, offer_id=offer.pk).first()
    if entry is not None and entry.status in LIVE_STATUSES:
        notify_admin_about_edit(entry.pk)
