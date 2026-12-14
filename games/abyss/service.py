"""Публикация предложений в Бездну и видимость раздела."""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from games.abyss.kinds import get_kind
from games.abyss.models import AbyssEntry

logger = logging.getLogger('application')

# Статус предложения, выложенного в Бездну (у каждой модели offer свой
# STATUS_ABYSS с этим значением). Такое предложение не правится автором и не
# стоит в очереди «отправленных».
OFFER_STATUS_ABYSS = 'abyss'


class AbyssError(Exception):
    """Ошибка с готовым текстом для модератора или автора."""


def abyss_public() -> bool:
    """Раздел открыт всем; до запуска его видят только staff."""
    return bool(getattr(settings, 'ABYSS_PUBLIC', False))


def abyss_visible_to(user) -> bool:
    if abyss_public():
        return True
    return bool(getattr(user, 'is_authenticated', False) and getattr(user, 'is_staff', False))


def entry_for_offer(kind_key: str, offer_id: int) -> AbyssEntry | None:
    return AbyssEntry.objects.filter(kind=kind_key, offer_id=offer_id).first()


@transaction.atomic
def publish_offer(kind_key: str, offer, *, by=None, note: str = ''):
    """«В ежедневные не берём, но публикуем в Бездне»: решение по отправленному предложению.

    Возвращает предложение в новом статусе. Автор получает уведомление,
    когда раздел открыт всем: до запуска ссылка вела бы в 404.
    """
    kind = get_kind(kind_key)
    if kind is None:
        raise AbyssError('Этот тип заданий пока не выкладывается в Бездну')
    offer = kind.model.objects.select_for_update().select_related('user').get(pk=offer.pk)
    if offer.status == OFFER_STATUS_ABYSS:
        raise AbyssError('Уже в Бездне')
    if offer.status != kind.model.STATUS_SENT:
        raise AbyssError('В Бездну можно выложить только отправленное предложение')
    if not offer.task_group_id or not kind.play_url(offer):
        raise AbyssError('Это предложение нельзя решить по ссылке')

    now = timezone.now()
    offer.status = OFFER_STATUS_ABYSS
    offer.admin_note = (note or '').strip()
    offer.save(update_fields=['status', 'admin_note', 'updated_at'])
    AbyssEntry.objects.update_or_create(
        kind=kind.key,
        offer_id=offer.pk,
        defaults={
            'task_group_id': offer.task_group_id,
            'author_id': offer.user_id,
            'status': AbyssEntry.STATUS_PUBLISHED,
            'published_by': by,
            'published_at': now,
            'moderator_note': '',
        },
    )
    if abyss_public():
        transaction.on_commit(lambda: _notify_author(kind.key, offer))
    return offer


def _notify_author(kind_key, offer) -> None:
    from games.notifications.catalog import notify_offer

    try:
        notify_offer('offer.abyss', kind_key, offer)
    except Exception:
        # Уведомление не должно отменять уже принятое решение.
        logger.exception('Failed to notify author about abyss offer %s:%s', kind_key, offer.pk)
