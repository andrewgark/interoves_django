"""Player submissions of Wikipedia articles for the daily Censorly schedule."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Iterable, Optional

from django.contrib.auth.models import User
from django.db import transaction

from games.club.offers.duplicates import CENSORLY, author_note, find_duplicates
from games.club.offers.profiles import profile_ready_for_offers
from games.models import CensorlyOffer, RandomCensorlyGame

logger = logging.getLogger('application')


class CensorlyOfferError(ValueError):
    """Ошибка с готовым текстом для автора."""


def prepare_for_publication(offer: CensorlyOffer) -> None:
    """Перед Бездной: партия по статье не должна стоять в ежедневном расписании."""
    from games.daily.catalog.censorly import CENSORLY_GAME_ID
    from games.models import GameTaskGroup

    links = GameTaskGroup.objects.filter(game_id=CENSORLY_GAME_ID, task_group_id=offer.party.task_group_id)
    if any(not link.is_random_game_link() for link in links):
        raise CensorlyOfferError('Эта статья уже стоит в ежедневных Цензурках')


@dataclass(frozen=True)
class CensorlyOfferRow:
    id: int
    wiki_title: str
    share_hash: str
    play_url: str
    status: str
    status_label: str
    comment: str
    admin_note: str
    created_at: Optional[str]
    accepted_number: Optional[str]

    def to_dict(self):
        return asdict(self)


@transaction.atomic
def create_offer(
    user: User, party: RandomCensorlyGame, *, comment: str = '', other_titles: Iterable[str] = (),
) -> CensorlyOffer:
    """``other_titles`` — прежние названия статьи: выпуск мог выйти до переименования."""
    if not hasattr(user, 'profile'):
        raise ValueError('Нужен профиль')
    ready, _missing = profile_ready_for_offers(user.profile)
    if not ready:
        raise ValueError('Заполните профиль и привяжите Telegram')
    party = RandomCensorlyGame.objects.select_for_update().get(pk=party.pk)
    existing = CensorlyOffer.objects.filter(
        user=user,
        party=party,
        status__in=(CensorlyOffer.STATUS_SENT, CensorlyOffer.STATUS_ACCEPTED),
    ).order_by('-updated_at').first()
    if existing is not None:
        return existing
    found = find_duplicates(CENSORLY, [party.wiki_title, *other_titles])
    note = author_note(CENSORLY, [match for matches in found.values() for match in matches], user)
    if note is not None and note.blocks:
        raise CensorlyOfferError(note.text)
    offer = CensorlyOffer.objects.create(user=user, party=party, comment=(comment or '').strip()[:4000])
    offer_id = offer.pk

    def _notify():
        try:
            from games.ops.telegram.bot.notify import notify_new_censorly_offer

            notify_new_censorly_offer(offer_id)
        except Exception:
            # Telegram must not fail the player's submission.
            logger.exception('Failed to notify admin about censorly offer %s', offer_id)

    transaction.on_commit(_notify)
    return offer


@transaction.atomic
def withdraw_offer(user: User, offer_id: int) -> CensorlyOffer:
    """Автор забирает отправленное предложение, пока редактор его не посмотрел.

    Галочка «если не возьмут — в Бездну» снимается вместе с ним: выложить
    в Бездну автор может и сам, отозванное для этого годится.
    """
    from games.abyss.models import AbyssEntry

    offer = CensorlyOffer.objects.select_for_update().select_related('party').filter(pk=offer_id, user=user).first()
    if offer is None:
        raise CensorlyOfferError('Предложение не найдено')
    if offer.status != CensorlyOffer.STATUS_SENT:
        raise CensorlyOfferError('Отозвать можно только предложение, которое ещё ждёт решения')
    offer.status = CensorlyOffer.STATUS_WITHDRAWN
    offer.save(update_fields=['status', 'updated_at'])
    AbyssEntry.objects.filter(kind='censorly', offer_id=offer.pk, status=AbyssEntry.STATUS_FALLBACK).delete()
    return offer


def serialize_offer(offer: CensorlyOffer) -> CensorlyOfferRow:
    created = offer.created_at.strftime('%Y-%m-%d') if offer.created_at else None
    number = offer.accepted_link.number if offer.accepted_link_id else None
    return CensorlyOfferRow(
        id=offer.pk,
        wiki_title=offer.party.wiki_title,
        share_hash=offer.party.share_hash,
        play_url=offer.party.play_url(),
        status=offer.status,
        status_label=offer.status_label,
        comment=offer.comment or '',
        admin_note=offer.admin_note or '',
        created_at=created,
        accepted_number=number,
    )


def list_user_offers(user: User) -> list[CensorlyOfferRow]:
    offers = CensorlyOffer.objects.filter(user=user).select_related('party', 'accepted_link')[:100]
    return [serialize_offer(offer) for offer in offers]
