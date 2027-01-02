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


def _check_not_taken(user: User, titles: Iterable[str]) -> None:
    found = find_duplicates(CENSORLY, list(titles))
    note = author_note(CENSORLY, [match for matches in found.values() for match in matches], user)
    if note is not None and note.blocks:
        raise CensorlyOfferError(note.text)


@transaction.atomic
def create_offer(
    user: User, party: RandomCensorlyGame, *, comment: str = '', other_titles: Iterable[str] = (),
) -> CensorlyOffer:
    """Черновик: автор смотрит, как вышла партия, и сам решает, отправить ли её (``send_offer``).

    ``other_titles`` — прежние названия статьи: выпуск мог выйти до переименования.
    """
    if not hasattr(user, 'profile'):
        raise ValueError('Нужен профиль')
    ready, _missing = profile_ready_for_offers(user.profile)
    if not ready:
        raise ValueError('Заполните профиль и привяжите Telegram')
    party = RandomCensorlyGame.objects.select_for_update().get(pk=party.pk)
    existing = CensorlyOffer.objects.filter(
        user=user,
        party=party,
        status__in=(CensorlyOffer.STATUS_DRAFT, CensorlyOffer.STATUS_SENT, CensorlyOffer.STATUS_ACCEPTED),
    ).order_by('-updated_at').first()
    if existing is not None:
        return existing
    _check_not_taken(user, [party.wiki_title, *other_titles])
    return CensorlyOffer.objects.create(
        user=user, party=party, status=CensorlyOffer.STATUS_DRAFT, comment=(comment or '').strip()[:4000],
    )


@transaction.atomic
def send_offer(offer: CensorlyOffer) -> CensorlyOffer:
    """Черновик уходит редакторам. Прежние названия статьи проверили при создании."""
    offer = CensorlyOffer.objects.select_for_update().select_related('party', 'user').get(pk=offer.pk)
    if offer.status != CensorlyOffer.STATUS_DRAFT:
        raise CensorlyOfferError('Отправить можно только черновик')
    # Пока черновик лежал, статью могли принять или выложить в Бездну.
    found = find_duplicates(CENSORLY, [offer.party.wiki_title])
    matches = [match for match in found.get(offer.party.wiki_title, ()) if match.offer_id != offer.pk]
    note = author_note(CENSORLY, matches, offer.user)
    if note is not None and note.blocks:
        raise CensorlyOfferError(note.text)
    offer.status = CensorlyOffer.STATUS_SENT
    offer.admin_note = ''
    offer.save(update_fields=['status', 'admin_note', 'updated_at'])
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
