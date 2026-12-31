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


def was_played(kind_key: str, offer) -> bool:
    """Задание выходило в Бездне, и его начинал кто-то, кроме автора, даже если его потом сняли.

    Снятое становится черновиком, но игроки остаются: по ссылке оно решается, а
    выложенное снова — то же задание с их посылками. Поэтому правка такого
    задания перепроверяет игроков, а не стирает их прогресс, ответ не меняется,
    а у Салатика — сетка (``update_offer_content(played=True)``). Пока задание
    никто, кроме автора, не начинал, его правят как черновик: автор, заметивший
    опечатку в ответе через минуту после публикации, не должен выкладывать задание
    заново под новым номером.
    """
    entry = AbyssEntry.objects.filter(kind=kind_key, offer_id=offer.pk, published_at__isnull=False).first()
    return entry is not None and entry_played(entry)


def entry_played(entry: AbyssEntry) -> bool:
    """Кто-то, кроме автора, отвечал, брал подсказку или начинал задание (игроки, команды, анонимы)."""
    from games.models import Attempt, HintAttempt, PlayerStartedGame, Task

    if entry.published_at is None or entry.task_group_id is None:
        return False
    # exclude(user_id=...) оставляет анонимов и команды (user_id IS NULL).
    others = {'user_id': entry.author_id}
    task_ids = list(Task.objects.filter(task_group_id=entry.task_group_id).values_list('pk', flat=True))
    return (
        PlayerStartedGame.objects.filter(task_group_id=entry.task_group_id).exclude(**others).exists()
        or Attempt.manager.filter(task_id__in=task_ids).exclude(**others).exists()
        or HintAttempt.objects.filter(hint__task_id__in=task_ids).exclude(**others).exists()
    )


def live_edit_allowed(kind_key: str, offer) -> bool:
    """Автор может править это предложение, хотя оно уже не черновик."""
    kind = get_kind(kind_key)
    if kind is None or not kind.live_edit or getattr(offer, 'status', None) != OFFER_STATUS_ABYSS:
        return False
    status = AbyssEntry.objects.filter(kind=kind_key, offer_id=offer.pk).values_list('status', flat=True).first()
    return status is not None and live_status_editable(kind, status)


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
