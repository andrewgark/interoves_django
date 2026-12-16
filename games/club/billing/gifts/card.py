"""Data for the gift card picture that the purchaser makes in the browser.

The browser draws the card; the server only says what goes on it. The QR code
is computed here, so the gift code never reaches a third-party QR service.
Personal lines (names, greeting) never come to the server at all.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

import segno
from django.conf import settings
from django.utils import timezone
from django.utils.formats import date_format

from games.club.billing.gifts.catalog import card_templates
from games.club.billing.gifts.offers import gift_duration_label

ACTIVATION_PATH = '/subscription/activate/'


def activation_url(code: str) -> str:
    """Link to the activation page with the code in the fragment.

    A fragment is never sent in requests, so the code stays out of access
    logs, proxies and the Referer of the next page.
    """
    return '{}{}#{}'.format(settings.SITE_BASE_URL.rstrip('/'), ACTIVATION_PATH, code)


def qr_rows(text: str) -> list[str]:
    """QR modules as rows of '0'/'1', without the quiet zone (the card adds it)."""
    qr = segno.make_qr(text, error='m', boost_error=False)
    return [''.join('1' if cell else '0' for cell in row) for row in qr.matrix]


def gift_card_payload(gift, code: str, *, now=None) -> dict:
    templates, default_template = card_templates(gift, now=now)
    url = activation_url(code)
    expires_label = ''
    if gift.expires_at:
        expires_label = date_format(
            timezone.localtime(gift.expires_at, ZoneInfo('Europe/Moscow')), 'j E Y',
        )
    return {
        'code': code,
        'months': gift.duration_months,
        'duration_label': gift_duration_label(gift),
        'activation_url': url,
        'activation_host': settings.SITE_BASE_URL.split('://', 1)[-1].rstrip('/'),
        'expires_label': expires_label,
        'qr': qr_rows(url),
        'templates': templates,
        'default_template': default_template,
    }
