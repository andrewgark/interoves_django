"""The New Year gift offer as pages show it: prices, the hub banner and the gift block."""
from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.formats import date_format

from games.club.billing.gifts.catalog import (
    NEW_YEAR_GIFT_TERM,
    discount_percent,
    gift_terms_on_sale,
    months_label,
    new_year_offer_active,
    new_year_offer_ends_at,
    price_in_months,
)

MOSCOW = ZoneInfo('Europe/Moscow')


def new_year_offer_last_day() -> str:
    """«31 декабря»: the last Moscow day the offer is sold."""
    ends_at = new_year_offer_ends_at()
    if ends_at is None:
        return ''
    return date_format(timezone.localtime(ends_at - timedelta(seconds=1), MOSCOW), 'j E')


def _format_rub(kopecks: int) -> str:
    rubles = kopecks / 100
    text = '{:,.0f}'.format(rubles) if kopecks % 100 == 0 else '{:,.2f}'.format(rubles)
    return text.replace(',', ' ') + ' ₽'


def gift_offers(*, yookassa_enabled: bool, now=None) -> list[dict]:
    """Gift terms on sale with prices, full prices and discounts; the six months first.

    The full price is the regular one-month price times the term, so the
    struck prices stay 600 ₽ / 1800 ₽ / 3600 ₽ whatever the sale prices are.
    """
    from games.club.billing.gifts.payments import yookassa_gift_amount, yookassa_regular_gift_amount
    from games.club.billing.tribute.config import ClubGiftProduct, configured_club_gift, regular_club_gift

    now = now or timezone.now()
    month_rub = yookassa_regular_gift_amount(1) if yookassa_enabled else 0
    month_eur_product = regular_club_gift(1)
    month_eur = month_eur_product.amount if month_eur_product is not None else 0
    offers = []
    for months in gift_terms_on_sale(now):
        tribute = configured_club_gift(months, now)
        rub = yookassa_gift_amount(months, now) if yookassa_enabled else 0
        if tribute is None and rub <= 0:
            continue
        rub_full = month_rub * months
        eur_full = month_eur * months
        rub_off = discount_percent(rub_full, rub)
        eur_off = discount_percent(eur_full, tribute.amount) if tribute is not None else 0
        offers.append({
            'months': months,
            'months_label': months_label(months),
            'is_new_year': months == NEW_YEAR_GIFT_TERM,
            'deal_months': (
                (price_in_months(rub, month_rub) or price_in_months(tribute.amount if tribute else 0, month_eur))
                if months == NEW_YEAR_GIFT_TERM else None
            ),
            'tribute_product': tribute,
            'tribute_was_label': ClubGiftProduct.format_eur(eur_full) if eur_off else '',
            'tribute_discount': eur_off,
            'yookassa_label': _format_rub(rub) if rub > 0 else '',
            'yookassa_was_label': _format_rub(rub_full) if rub > 0 and rub_off else '',
            'yookassa_discount': rub_off if rub > 0 else 0,
        })
    offers.sort(key=lambda offer: not offer['is_new_year'])
    return offers


def new_year_gift_on_sale(now=None) -> bool:
    """The six-month gift can be bought right now through at least one provider."""
    if not new_year_offer_active(now):
        return False
    return any(offer['is_new_year'] for offer in gift_offers(yookassa_enabled=_yookassa_enabled(), now=now))


def new_year_deal_months(now=None) -> int | None:
    """4 in «6 месяцев по цене 4», when the offer is on sale and the number is whole."""
    if not new_year_offer_active(now):
        return None
    for offer in gift_offers(yookassa_enabled=_yookassa_enabled(), now=now):
        if offer['is_new_year']:
            return offer['deal_months']
    return None


def _yookassa_enabled() -> bool:
    from games.club.billing.yookassa.club import club_yookassa_enabled

    return club_yookassa_enabled()
