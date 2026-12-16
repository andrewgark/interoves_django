"""Hidden Club subscription checkout at /subscription/."""
from __future__ import annotations

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from games.club.access.archive import get_club_subscription, has_club_access
from games.club.billing.gifts.card import gift_card_payload
from games.club.billing.gifts.catalog import (
    NEW_YEAR_COMPARE_MONTHS,
    NEW_YEAR_GIFT_TERM,
    gift_terms_on_sale,
    months_label,
    new_year_offer_ends_at,
)
from games.club.billing.gifts.offers import claim_gift, decrypt_gift_code, gift_duration_label, purchaser_gifts
from games.club.billing.gifts.payments import start_tribute_gift, start_yookassa_gift, yookassa_gift_amount
from games.club.billing.tribute.config import (
    ClubGiftProduct,
    club_archive_gating_enabled,
    club_checkout_enabled,
    club_management_url,
    configured_club_gift,
    configured_club_product,
    merchant_public_copy,
)
from games.club.billing.yookassa.club import (
    AMOUNT_INTRO_KOPECKS,
    AMOUNT_MONTHLY_KOPECKS,
    add_calendar_months,
    cancel_yookassa_subscription,
    club_yookassa_enabled,
    detach_yookassa_payment_method,
    initial_monthly_amount_kopecks,
    intro_available,
    renewal_pending_at_detach,
    resume_yookassa_subscription,
    start_monthly_subscription,
    yookassa_recurring_enabled,
)
from games.club.link import user_has_telegram_link
from games.identity import has_profile
from games.models import ClubSubscription, ClubSubscriptionEvent, SavedPaymentMethod, SubscriptionGift
from games.ops.analytics.events import (
    YANDEX_GOAL_SUBSCRIPTION_CHECKOUT,
    YANDEX_GOAL_SUBSCRIPTION_VIEW,
    queue_pending_goal,
    yandex_goal_payload,
)
from games.site.pages import NEW_UI_PROJECT, _project_urls_context

logger = logging.getLogger('games.views.subscription')

MOSCOW = ZoneInfo('Europe/Moscow')


def _user_tz(request):
    try:
        profile = getattr(request.user, 'profile', None)
        name = getattr(profile, 'timezone', None) or 'Europe/Moscow'
        return ZoneInfo(name)
    except Exception:
        return MOSCOW


def format_club_date(dt, tz) -> str:
    if dt is None:
        return ''
    local = timezone.localtime(dt, tz)
    return date_format(local, 'j E Y')


def _format_minor_amount(amount: int, currency: str) -> str:
    major = amount / 100
    display = '{:,.0f}'.format(major) if major == int(major) else '{:,.2f}'.format(major)
    display = display.replace(',', ' ')
    return '{} {}'.format(display, currency)


def _display_status(subscription: ClubSubscription | None, *, now=None) -> str:
    if subscription is None:
        return 'none'
    return subscription.effective_status(now)


def _price_label(subscription: ClubSubscription | None) -> str:
    if subscription is None or not subscription.currency or not subscription.amount:
        return ''
    major = subscription.amount / 100
    if major == int(major):
        display = '{:,.0f}'.format(major).replace(',', ' ')
    else:
        display = '{:,.2f}'.format(major).replace(',', ' ')
    if subscription.currency == 'RUB':
        if subscription.provider == ClubSubscription.PROVIDER_YOOKASSA:
            return '{} ₽ в месяц'.format('{:,.0f}'.format(AMOUNT_MONTHLY_KOPECKS / 100).replace(',', ' '))
        return '{} ₽ в месяц'.format(display)
    if subscription.currency == 'EUR':
        return '€{} в месяц'.format(display)
    if subscription.currency == 'USD':
        return '${} в месяц'.format(display)
    return '{} {} в месяц'.format(display, subscription.currency)


def _preferred_provider(request):
    """Which way to pay to put first: ЮKassa in Russia, Tribute elsewhere.

    Only an ordering hint (both stay on the page), so the site-version
    country guess is good enough; unknown keeps the usual order.
    """
    from games.site.http.visitor_country import visitor_country

    if request.get_host().split(':')[0].startswith('ru.'):
        return 'yookassa'
    country = visitor_country(request)
    if country == 'RU':
        return 'yookassa'
    if country and country != 'unknown':
        return 'tribute'
    return ''


def _archive_pitch(user):
    from games.club.offers.archive_pitch import archive_pitch

    try:
        return archive_pitch(user)
    except Exception:
        return None


def _gift_subscription_offers(yk_enabled: bool, *, now=None) -> list[dict]:
    """Gift terms on sale, the New Year offer first, with prices from the server config."""
    one_month_tribute = configured_club_gift(1)
    one_month_yookassa = yookassa_gift_amount(1) if yk_enabled else 0
    offers = []
    for gift_months in gift_terms_on_sale(now):
        tribute_gift = configured_club_gift(gift_months)
        yookassa_amount = yookassa_gift_amount(gift_months) if yk_enabled else 0
        if tribute_gift is None and yookassa_amount <= 0:
            continue
        promo = gift_months == NEW_YEAR_GIFT_TERM
        # «6 месяцев по цене 5»: the struck price is six one-month gifts.
        yookassa_was = one_month_yookassa * NEW_YEAR_COMPARE_MONTHS if promo else 0
        tribute_was = (
            one_month_tribute.amount * NEW_YEAR_COMPARE_MONTHS
            if promo and one_month_tribute is not None and tribute_gift is not None else 0
        )
        offers.append({
            'months': gift_months,
            'months_label': months_label(gift_months),
            'is_new_year': promo,
            'tribute_product': tribute_gift,
            'tribute_was_label': (
                ClubGiftProduct.format_eur(tribute_was)
                if tribute_gift is not None and tribute_was > tribute_gift.amount else ''
            ),
            'yookassa_label': (
                _format_minor_amount(yookassa_amount, '₽')
                if yookassa_amount > 0 else ''
            ),
            'yookassa_was_label': (
                _format_minor_amount(yookassa_was, '₽')
                if yookassa_amount > 0 and yookassa_was > yookassa_amount else ''
            ),
        })
    offers.sort(key=lambda offer: not offer['is_new_year'])
    return offers


def _new_year_offer_last_day() -> str:
    """«31 декабря»: the last Moscow day the offer is sold."""
    ends_at = new_year_offer_ends_at()
    if ends_at is None:
        return ''
    return date_format(timezone.localtime(ends_at - timedelta(seconds=1), MOSCOW), 'j E')


def _subscription_page_context(request):
    if (request.user.is_authenticated
            and (request.user.is_staff or request.user.is_superuser)
            and request.GET.get('approval_preview') == '1'):
        # Presentation-only values: do not load credentials or construct model
        # instances. Preview must work even before billing has been enabled.
        return {
            'page_title': 'Клубная подписка',
            'robots_noindex': True,
            'approval_preview': True,
            'club_archive_gating_enabled': club_archive_gating_enabled(),
            'saved_payment_method_label': 'Банковская карта •••• 4242',
            'has_club_access': True,  # Display only; no entitlement is granted.
            'paid_until_label': format_club_date(
                add_calendar_months(timezone.now(), 1), _user_tz(request),
            ),
            **_project_urls_context(NEW_UI_PROJECT),
        }
    telegram_linked = False
    if request.user.is_authenticated and has_profile(request.user):
        telegram_linked = user_has_telegram_link(request.user)
    subscription = get_club_subscription(request.user) if request.user.is_authenticated else None
    now = timezone.now()
    status = _display_status(subscription, now=now)
    tz = _user_tz(request)
    paid_until_label = format_club_date(subscription.paid_until, tz) if subscription else ''
    if subscription and not subscription.paid_until:
        active_entitlement = subscription.entitlements.filter(
            kind__in=('gift', 'manual'),
            revoked_at__isnull=True, starts_at__lte=now,
        ).order_by('-ends_at').first()
        if active_entitlement:
            paid_until_label = (
                'навсегда' if active_entitlement.ends_at is None
                else format_club_date(active_entitlement.ends_at, tz)
            )
    is_yookassa = bool(
        subscription and subscription.provider == ClubSubscription.PROVIDER_YOOKASSA
    )
    is_monthly = bool(subscription and subscription.plan == ClubSubscription.PLAN_MONTHLY)
    show_next_charge = bool(
        status == ClubSubscription.STATUS_ACTIVE
        and subscription
        and subscription.paid_until
        and subscription.auto_renew
    )
    next_charge_amount_label = ''
    if show_next_charge and is_yookassa and is_monthly:
        next_charge_amount_label = '600 ₽ — {}'.format(paid_until_label)
    eur = configured_club_product('eur')
    seller, seller_url = merchant_public_copy()
    show_checkout = status in ('none', ClubSubscription.STATUS_EXPIRED, ClubSubscription.STATUS_PENDING)
    if status == ClubSubscription.STATUS_PENDING and subscription and subscription.grants_access(now):
        show_checkout = False
    intro = intro_available(subscription)
    monthly_amount = initial_monthly_amount_kopecks(subscription)
    monthly_intro_label = _format_minor_amount(AMOUNT_INTRO_KOPECKS, '₽')
    monthly_regular_label = _format_minor_amount(AMOUNT_MONTHLY_KOPECKS, '₽')
    tribute_intro_used = bool(
        subscription
        and eur
        and eur.first_amount
        and subscription.events.filter(
            event_name='new_subscription',
            result__in=(ClubSubscriptionEvent.RESULT_APPLIED, ClubSubscriptionEvent.RESULT_ANOMALY),
            payload_excerpt__amount=eur.first_amount,
        ).exists()
    )
    yk_enabled = club_yookassa_enabled()
    saved_method = (SavedPaymentMethod.objects.filter(
        user=request.user, provider='yookassa', is_active=True,
        provider_payment_method_id__isnull=False,
    ).exclude(provider_payment_method_id='').first() if request.user.is_authenticated else None)
    gift_subscription_offers = _gift_subscription_offers(yk_enabled, now=now)
    return {
        'page_title': 'Клубная подписка',
        'robots_noindex': True,
        'telegram_linked': telegram_linked,
        'has_profile_user': bool(request.user.is_authenticated and has_profile(request.user)),
        'telegram_username': (
            request.user.profile.telegram_username
            if telegram_linked else ''
        ),
        'club_status': status,
        'has_club_access': has_club_access(request.user, now=now),
        'club_subscription': subscription,
        'paid_until_label': paid_until_label,
        'next_charge_label': paid_until_label if show_next_charge else '',
        'next_charge_amount_label': next_charge_amount_label,
        'price_label': _price_label(subscription),
        'show_checkout': show_checkout,
        'club_archive_gating_enabled': club_archive_gating_enabled(),
        'club_checkout_enabled': club_checkout_enabled(),
        'club_yookassa_enabled': yk_enabled,
        'yookassa_recurring_enabled': yookassa_recurring_enabled(),
        'club_eur': eur,
        'club_management_url': club_management_url(),
        'tribute_seller': seller,
        'tribute_seller_url': seller_url,
        'telegram_linked_notice': request.GET.get('telegram') == 'linked',
        'payment_return': request.GET.get('payment') == 'return',
        'gift_payment_return': request.GET.get('payment') == 'gift-return',
        'payment_success_return': (
            request.GET.get('payment') == 'return'
            and has_club_access(request.user, now=now)
        ),
        'is_yookassa': is_yookassa,
        'preferred_provider': _preferred_provider(request),
        'club_pitch': (
            _archive_pitch(request.user)
            if request.user.is_authenticated and not has_club_access(request.user, now=now) else None
        ),
        'is_monthly_plan': is_monthly,
        'saved_payment_method_label': saved_method.display_name if saved_method else '',
        'payment_method_detached': bool(
            subscription and subscription.payment_method_detached_at and not saved_method
        ),
        'renewal_pending_at_detach': renewal_pending_at_detach(subscription),
        'can_resume_yookassa': bool(saved_method and subscription
                                    and saved_method.method_type == 'bank_card'
                                    and subscription.saved_payment_method_id == saved_method.pk),
        'intro_available': intro,
        'tribute_intro_available': intro and not tribute_intro_used,
        'monthly_amount_kopecks': monthly_amount,
        'monthly_intro_kopecks': AMOUNT_INTRO_KOPECKS,
        'monthly_regular_kopecks': AMOUNT_MONTHLY_KOPECKS,
        'monthly_intro_label': monthly_intro_label,
        'monthly_regular_label': monthly_regular_label,
        'monthly_cta_label': 'Подписаться за {}'.format(
            monthly_intro_label if intro else monthly_regular_label,
        ),
        'gift_subscription_offers': gift_subscription_offers,
        'new_year_offer_last_day': _new_year_offer_last_day(),
        'purchased_subscription_gifts': purchaser_gifts(request.user) if request.user.is_authenticated else [],
        **_project_urls_context(NEW_UI_PROJECT),
    }


@never_cache
@require_http_methods(['GET'])
def subscription_page(request):
    context = _subscription_page_context(request)
    if not context.get('approval_preview'):
        queue_pending_goal(
            request,
            YANDEX_GOAL_SUBSCRIPTION_VIEW,
            params={'provider': 'club'},
            key='subscription_view',
        )
    return render(request, 'ui/subscription.html', context)


@login_required
@require_http_methods(['POST'])
def subscription_claim_gift(request):
    rate_key = 'subscription-gift-claim:{}'.format(request.user.pk)
    try:
        if cache.add(rate_key, 1, timeout=60):
            attempts = 1
        else:
            attempts = cache.incr(rate_key)
        if attempts > 10:
            messages.error(request, 'Слишком много попыток. Попробуйте через минуту.')
            return redirect('new_subscription')
    except Exception:
        logger.exception('subscription_gift_claim_rate_limit_failed user_id=%s', request.user.pk)
        messages.error(request, 'Не удалось проверить лимит попыток. Попробуйте через минуту.')
        return redirect('new_subscription')
    code = request.POST.get('code', '')
    try:
        gift, entitlement = claim_gift(code=code, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            'Подарок активирован: подписка Inter Oves {}.'.format(gift_duration_label(gift)),
        )
    return redirect('new_subscription')


@login_required
@require_http_methods(['POST'])
def subscription_reveal_gift_code(request, gift_id):
    gift = SubscriptionGift.objects.filter(
        pk=gift_id,
        purchaser=request.user,
        status__in=(SubscriptionGift.STATUS_PAID, SubscriptionGift.STATUS_CLAIMED),
    ).first()
    if gift is None:
        return JsonResponse(
            {'status': 'error', 'message': 'Код подарка недоступен.'},
            status=404,
        )
    code = decrypt_gift_code(gift)
    if not code:
        return JsonResponse(
            {'status': 'error', 'message': 'Не удалось прочитать код подарка.'},
            status=500,
        )
    response = JsonResponse({'status': 'ok', 'code': code})
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_http_methods(['POST'])
def subscription_gift_card(request, gift_id):
    """What the purchaser's gift card shows: only for a paid, unused gift of theirs.

    Read-only: making the card again never creates a code or touches the gift.
    """
    gift = SubscriptionGift.objects.filter(
        pk=gift_id, purchaser=request.user, status=SubscriptionGift.STATUS_PAID,
    ).first()
    if gift is None or gift.is_forever or not gift.duration_months:
        return JsonResponse(
            {'status': 'error', 'message': 'Открытку можно сделать только для оплаченного неактивированного подарка.'},
            status=404,
        )
    code = decrypt_gift_code(gift)
    if not code:
        return JsonResponse(
            {'status': 'error', 'message': 'Не удалось прочитать код подарка.'},
            status=500,
        )
    response = JsonResponse({'status': 'ok', **gift_card_payload(gift, code)})
    response['Cache-Control'] = 'no-store'
    return response


@never_cache
@require_http_methods(['GET'])
def subscription_activate_page(request):
    """Where the QR code of a gift card leads. Opening it never activates the gift.

    The code arrives in the URL fragment, which the page script reads; the
    server never sees it here. The page loads no analytics, since counters
    report the full address, fragment included.
    """
    return render(request, 'site/subscription_activate.html', {
        'page_title': 'Активация подарка',
        'robots_noindex': True,
        'yandex_metrika_counter_id': 0,
        'has_profile_user': bool(request.user.is_authenticated and has_profile(request.user)),
        'has_club_access': (
            has_club_access(request.user) if request.user.is_authenticated else False
        ),
        **_project_urls_context(NEW_UI_PROJECT),
    })


@login_required
@require_http_methods(['POST'])
def subscription_gift_tribute_start(request):
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    try:
        months = int(request.POST.get('months') or '')
    except (TypeError, ValueError):
        return JsonResponse({'status': 'error', 'reason': 'months', 'message': 'Выберите срок подарка.'}, status=400)
    result = start_tribute_gift(user=request.user, months=months)
    if not result.ok:
        return JsonResponse({'status': 'error', 'reason': 'gift_checkout', 'message': result.message}, status=result.http_status)
    return JsonResponse({'status': 'ok', 'payment_url': result.payment_url})


@login_required
@require_http_methods(['POST'])
def subscription_gift_yookassa_start(request):
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    try:
        months = int(request.POST.get('months') or '')
    except (TypeError, ValueError):
        return JsonResponse({'status': 'error', 'reason': 'months', 'message': 'Выберите срок подарка.'}, status=400)
    result = start_yookassa_gift(
        user=request.user,
        months=months,
        return_url=request.build_absolute_uri('/subscription/?payment=gift-return'),
    )
    if not result.ok:
        return JsonResponse({'status': 'error', 'reason': 'gift_checkout', 'message': result.message}, status=result.http_status)
    return JsonResponse({'status': 'ok', 'payment_url': result.payment_url})


def _auth_json_guard(request):
    if not request.user.is_authenticated:
        return JsonResponse(
            {'status': 'error', 'reason': 'login', 'message': 'Сессия истекла. Войдите снова.'},
            status=401,
        )
    if not has_profile(request.user):
        return JsonResponse(
            {'status': 'error', 'reason': 'profile', 'message': 'Сначала создайте профиль Inter Oves.'},
            status=403,
        )
    return None


def _notify_subscription_start_failure(request, *, provider: str, reason: str, message: str, currency: str = ''):
    if not request.user.is_authenticated:
        return
    from games.ops.telegram.bot.notify import notify_admin_club_subscription_attempt_failed

    notify_admin_club_subscription_attempt_failed(
        request.user,
        provider=provider,
        reason=reason,
        message=message,
        currency=currency,
    )


@require_http_methods(['POST'])
def subscription_checkout(request):
    """Tribute EUR (and optional Tribute RUB) checkout — unchanged path."""
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    if not user_has_telegram_link(request.user):
        message = 'Сначала привяжите Telegram, чтобы Tribute мог открыть клубный доступ.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='telegram_unlinked', message=message,
        )
        return JsonResponse(
            {
                'status': 'error',
                'reason': 'telegram_unlinked',
                'message': message,
            },
            status=409,
        )
    if not club_checkout_enabled():
        message = 'Оформление клубной подписки пока не настроено.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='club_config', message=message,
        )
        return JsonResponse(
            {'status': 'error', 'reason': 'club_config', 'message': message},
            status=503,
        )
    status = _display_status(get_club_subscription(request.user))
    if status in (ClubSubscription.STATUS_ACTIVE, ClubSubscription.STATUS_CANCELLED):
        message = 'Подписка уже оформлена.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='already_subscribed', message=message,
        )
        return JsonResponse(
            {
                'status': 'error',
                'reason': 'already_subscribed',
                'message': message,
            },
            status=409,
        )
    currency = str(request.POST.get('currency') or '').strip().lower()
    if currency not in ('rub', 'eur'):
        message = 'Выберите способ оплаты.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='currency', message=message, currency=currency,
        )
        return JsonResponse(
            {'status': 'error', 'reason': 'currency', 'message': message},
            status=400,
        )
    if currency == 'rub':
        message = 'Российская карта оплачивается через ЮKassa.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='use_yookassa', message=message, currency=currency,
        )
        return JsonResponse(
            {
                'status': 'error',
                'reason': 'use_yookassa',
                'message': message,
            },
            status=400,
        )
    product = configured_club_product(currency)
    if product is None:
        message = 'Этот вариант оплаты пока не настроен.'
        _notify_subscription_start_failure(
            request, provider='tribute', reason='club_config', message=message, currency=currency,
        )
        return JsonResponse(
            {'status': 'error', 'reason': 'club_config', 'message': message},
            status=503,
        )
    logger.info(
        'club_checkout_start user_id=%s currency=%s subscription_id=%s',
        request.user.pk, product.currency, product.subscription_id,
    )
    return JsonResponse({
        'status': 'ok',
        'payment_url': product.web_url,
        'analytics_events': [
            yandex_goal_payload(
                YANDEX_GOAL_SUBSCRIPTION_CHECKOUT,
                params={
                    'provider': 'tribute',
                    'currency': product.currency.lower(),
                    'amount': product.amount,
                },
                key='subscription_checkout_start:{}:{}'.format(request.user.pk, product.currency),
            ),
        ],
    })


@require_http_methods(['POST'])
def subscription_yookassa_monthly_start(request):
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    return_url = request.build_absolute_uri('/subscription/?payment=return')
    result = start_monthly_subscription(request.user, return_url=return_url)
    if not result.ok:
        _notify_subscription_start_failure(
            request,
            provider='yookassa',
            reason=result.reason,
            message=result.message,
            currency='RUB',
        )
        return JsonResponse(
            {'status': 'error', 'reason': result.reason, 'message': result.message},
            status=result.http_status,
        )
    amount = result.payment.amount if result.payment else initial_monthly_amount_kopecks(
        get_club_subscription(request.user),
    )
    return JsonResponse({
        'status': 'ok',
        'payment_url': result.confirmation_url,
        'analytics_events': [
            yandex_goal_payload(
                YANDEX_GOAL_SUBSCRIPTION_CHECKOUT,
                params={'provider': 'yookassa', 'plan': 'monthly', 'amount': amount},
                key='subscription_yk_monthly:{}:{}'.format(
                    request.user.pk, getattr(result.payment, 'pk', 'x'),
                ),
            ),
        ],
    })


@require_http_methods(['POST'])
@never_cache
def subscription_payment_method_detach(request):
    # No profile or feature-flag prerequisite: every authenticated owner can detach.
    if not request.user.is_authenticated:
        return JsonResponse({'status': 'error', 'reason': 'login'}, status=401)
    result = detach_yookassa_payment_method(request.user)
    subscription = ClubSubscription.objects.filter(user=request.user).first()
    message = result.message
    if subscription and subscription.grants_access():
        message += ' Доступ к подписке сохранится до {}.'.format(
            format_club_date(subscription.paid_until, _user_tz(request)),
        )
    messages.success(request, message)
    return JsonResponse({'status': 'ok', 'message': message})


@require_http_methods(['POST'])
def subscription_yookassa_cancel(request):
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    result = cancel_yookassa_subscription(request.user)
    if not result.ok:
        return JsonResponse(
            {'status': 'error', 'reason': result.reason, 'message': result.message},
            status=result.http_status,
        )
    return JsonResponse({'status': 'ok', 'message': result.message})


@require_http_methods(['POST'])
def subscription_yookassa_resume(request):
    guard = _auth_json_guard(request)
    if guard is not None:
        return guard
    result = resume_yookassa_subscription(request.user)
    if not result.ok:
        return JsonResponse(
            {'status': 'error', 'reason': result.reason, 'message': result.message},
            status=result.http_status,
        )
    return JsonResponse({'status': 'ok', 'message': result.message})
