from django.conf import settings
from django.core.checks import Error, Warning, register

from games.club.billing.tribute.config import (
    club_configuration_errors,
    club_gift_configuration_errors,
    club_product_configuration,
    configuration_errors,
    next_game_vote_configuration_errors,
    product_configuration,
)


@register()
def tribute_configuration_check(app_configs, **kwargs):
    errors = []
    if getattr(settings, 'TRIBUTE_ENABLED', False):
        errors.extend(
            Error(message, id='games.E_TRIBUTE_CONFIG')
            for message in configuration_errors()
        )

    _products, product_errors = product_configuration()
    any_product_value = any(
        str(getattr(settings, name, '') or '').strip()
        for name in (
            'TRIBUTE_REGULAR_PRODUCT_ID',
            'TRIBUTE_REGULAR_PRODUCT_WEB_URL',
            'TRIBUTE_REGULAR_PRODUCT_AMOUNT',
            'TRIBUTE_REGULAR_PRODUCT_CURRENCY',
            'TRIBUTE_DISCOUNT_PRODUCT_ID',
            'TRIBUTE_DISCOUNT_PRODUCT_WEB_URL',
            'TRIBUTE_DISCOUNT_PRODUCT_AMOUNT',
            'TRIBUTE_DISCOUNT_PRODUCT_CURRENCY',
        )
    )
    if any_product_value and product_errors and not getattr(settings, 'TRIBUTE_ENABLED', False):
        errors.extend(Warning(message, id='games.W_TRIBUTE_CONFIG') for message in product_errors)

    if getattr(settings, 'CLUB_PAYMENTS_ENABLED', False):
        errors.extend(
            Error(message, id='games.E_CLUB_TRIBUTE_CONFIG')
            for message in club_configuration_errors()
        )
    else:
        _club_products, club_errors = club_product_configuration()
        any_club_value = any(
            str(getattr(settings, name, '') or '').strip()
            for name in (
                'TRIBUTE_CLUB_SUBSCRIPTION_RUB_ID',
                'TRIBUTE_CLUB_SUBSCRIPTION_RUB_URL',
                'TRIBUTE_CLUB_SUBSCRIPTION_EUR_ID',
                'TRIBUTE_CLUB_SUBSCRIPTION_EUR_URL',
            )
        )
        if any_club_value and club_errors:
            errors.extend(Warning(message, id='games.W_CLUB_TRIBUTE_CONFIG') for message in club_errors)

    gift_errors = club_gift_configuration_errors()
    gift_enabled = any(
        str(getattr(settings, name, '') or '').strip()
        for name in (
            'TRIBUTE_CLUB_GIFT_EUR_1_ID', 'TRIBUTE_CLUB_GIFT_EUR_1_URL', 'TRIBUTE_CLUB_GIFT_EUR_1_AMOUNT',
            'TRIBUTE_CLUB_GIFT_EUR_3_ID', 'TRIBUTE_CLUB_GIFT_EUR_3_URL', 'TRIBUTE_CLUB_GIFT_EUR_3_AMOUNT',
            'TRIBUTE_CLUB_GIFT_EUR_6_ID', 'TRIBUTE_CLUB_GIFT_EUR_6_URL',
            'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID', 'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL',
            'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_ID', 'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_URL',
        )
    )
    if gift_enabled and gift_errors:
        errors.extend(
            Error(message, id='games.E_CLUB_GIFT_CONFIG')
            if getattr(settings, 'CLUB_PAYMENTS_ENABLED', False)
            else Warning(message, id='games.W_CLUB_GIFT_CONFIG')
            for message in gift_errors
        )

    vote_errors = next_game_vote_configuration_errors()
    any_vote_value = any(
        str(getattr(settings, name, '') or '').strip()
        for name in (
            'TRIBUTE_NEXT_GAME_VOTE_REDACTLE_URL',
            'TRIBUTE_NEXT_GAME_VOTE_REDACTLE_DONATION_REQUEST_ID',
            'TRIBUTE_NEXT_GAME_VOTE_CRYPTIC_URL',
            'TRIBUTE_NEXT_GAME_VOTE_CRYPTIC_DONATION_REQUEST_ID',
            'TRIBUTE_NEXT_GAME_VOTE_LOGIC_PUZZLES_URL',
            'TRIBUTE_NEXT_GAME_VOTE_LOGIC_PUZZLES_DONATION_REQUEST_ID',
        )
    )
    if any_vote_value and vote_errors:
        errors.extend(Warning(message, id='games.W_NEXT_GAME_VOTE_TRIBUTE') for message in vote_errors)
    return errors
