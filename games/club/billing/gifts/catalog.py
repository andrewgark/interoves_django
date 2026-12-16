"""Which gift subscription terms are sold, and until when.

One- and three-month gifts are always on sale. Until
``CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT`` they cost less (New Year prices), and the
six-month gift is sold at all (six months for the price of four). The end date
limits new purchases only: a gift that was paid for keeps its code, and a
payment started before the end is honoured at the price it was started with.

The full price shown struck through is the regular one-month price times the
term: 600 ₽, 1800 ₽, 3600 ₽.
"""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

MOSCOW = ZoneInfo('Europe/Moscow')

# Every term a paid gift can have, in the order the page offers them.
GIFT_TERMS = (1, 3, 6)
# Terms that are always on sale.
REGULAR_GIFT_TERMS = frozenset({1, 3})
NEW_YEAR_GIFT_TERM = 6
# Always-sold terms with a separate, lower price while the offer runs. The
# six-month gift is sold only then, so its one price is the New Year price.
NEW_YEAR_PRICED_TERMS = REGULAR_GIFT_TERMS

CARD_NEW_YEAR = 'new_year'
CARD_UNIVERSAL = 'universal'


def new_year_offer_ends_at() -> datetime | None:
    """The first moment the offer is no longer sold; None when the setting is unreadable."""
    raw = str(getattr(settings, 'CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT', '') or '').strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if timezone.is_naive(value):
        value = value.replace(tzinfo=MOSCOW)
    return value


def new_year_offer_active(now=None) -> bool:
    # An unreadable end date closes the offer rather than selling it forever.
    ends_at = new_year_offer_ends_at()
    return ends_at is not None and (now or timezone.now()) < ends_at


def gift_term_on_sale(months, now=None) -> bool:
    try:
        months = int(months)
    except (TypeError, ValueError):
        return False
    if months in REGULAR_GIFT_TERMS:
        return True
    return months == NEW_YEAR_GIFT_TERM and new_year_offer_active(now)


def gift_terms_on_sale(now=None) -> tuple[int, ...]:
    return tuple(months for months in GIFT_TERMS if gift_term_on_sale(months, now))


def discount_percent(full: int, amount: int) -> int:
    """Whole percent off the full price, rounded half up; 0 when there is no discount."""
    if full <= 0 or amount <= 0 or amount >= full:
        return 0
    return int((Decimal(full - amount) * 100 / Decimal(full)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def price_in_months(amount: int, one_month: int) -> int | None:
    """«по цене 4»: how many regular months the price buys, when it is a whole number."""
    if one_month <= 0 or amount <= 0 or amount % one_month:
        return None
    return amount // one_month


def months_label(months: int) -> str:
    """«1 месяц», «3 месяца», «6 месяцев»."""
    months = int(months)
    mod_100 = months % 100
    if 11 <= mod_100 <= 14:
        word = 'месяцев'
    elif months % 10 == 1:
        word = 'месяц'
    elif 2 <= months % 10 <= 4:
        word = 'месяца'
    else:
        word = 'месяцев'
    return '{} {}'.format(months, word)


def card_templates(gift, now=None) -> tuple[list[str], str]:
    """Card templates a gift may use, and the one to show first.

    The universal card is always there. The New Year card belongs to gifts
    bought before the offer ended, so a gift bought for the holidays keeps it
    in January; it is the default only while the offer runs.
    """
    ends_at = new_year_offer_ends_at()
    templates = []
    # created_at is when checkout started: a payment confirmed just after
    # midnight still belongs to the holidays.
    if ends_at is not None and gift.created_at is not None and gift.created_at < ends_at:
        templates.append(CARD_NEW_YEAR)
    templates.append(CARD_UNIVERSAL)
    default = CARD_NEW_YEAR if CARD_NEW_YEAR in templates and new_year_offer_active(now) else CARD_UNIVERSAL
    return templates, default
