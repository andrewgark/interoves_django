"""Автор забирает отправленное предложение, пока редакторы его не решили.

Так для всех типов: предложение снова черновик, как будто его не отправляли
(``sent_at`` стирается, иначе редакторы увидели бы его «на доработке»).
Согласие «если не возьмут — в Бездну» снимается, кнопки в админ-чате гаснут.
"""

from __future__ import annotations

from django.db import transaction


class OfferWithdrawError(ValueError):
    """Ошибка с готовым текстом для автора."""


@transaction.atomic
def withdraw_offer(kind_key: str, user, offer_id: int):
    from games.abyss.kinds import get_kind
    from games.abyss.service import drop_fallback

    kind = get_kind(kind_key)
    if kind is None:
        raise OfferWithdrawError('Неизвестный тип задания')
    model = kind.model
    offer = model.objects.select_for_update().filter(pk=offer_id, user=user).first()
    if offer is None:
        raise OfferWithdrawError('Предложение не найдено')
    if offer.status != model.STATUS_SENT:
        raise OfferWithdrawError('Отозвать можно только предложение, которое ещё ждёт решения')
    message_id = offer.admin_message_id
    offer.status = model.STATUS_DRAFT
    offer.admin_message_id = None
    fields = ['status', 'admin_message_id', 'updated_at']
    if hasattr(offer, 'sent_at'):
        offer.sent_at = None
        fields.append('sent_at')
    offer.save(update_fields=fields)
    drop_fallback(kind.key, offer.pk)

    def mark():
        from games.ops.telegram.bot.offers import mark_withdrawn

        mark_withdrawn(kind.key, offer.pk, message_id)

    transaction.on_commit(mark)
    return offer
