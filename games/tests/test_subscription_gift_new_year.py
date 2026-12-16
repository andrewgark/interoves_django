"""New Year gift offer (six months for the price of five) and gift cards."""
import json
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from allauth.socialaccount.models import SocialApp
from django.contrib.auth.models import User
from django.contrib.sites.models import Site
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from games.club.billing.gifts.card import activation_url, qr_rows
from games.club.billing.gifts.catalog import (
    card_templates,
    gift_term_on_sale,
    gift_terms_on_sale,
    months_label,
    new_year_offer_active,
)
from games.club.billing.gifts.offers import claim_gift, create_paid_gift, decrypt_gift_code
from games.club.billing.gifts.payments import (
    process_tribute_gift_purchase,
    process_yookassa_gift_event,
    start_tribute_gift,
    start_yookassa_gift,
)
from games.club.billing.tribute.config import club_gift_configuration_errors, club_gift_products_by_id
from games.club.billing.tribute.util import compute_webhook_signature
from games.club.billing.yookassa.club import add_calendar_months
from games.models import (
    ClubEntitlement,
    ClubSubscription,
    Profile,
    SubscriptionGift,
    SubscriptionGiftAdminAlertOutbox,
    SubscriptionGiftPayment,
)
from games.tests.test_subscription_gift_payments import GIFT_SETTINGS

MOSCOW = ZoneInfo('Europe/Moscow')
RETURN_URL = 'https://interoves.com/subscription/?payment=gift-return'


def _iso(delta):
    return (timezone.now() + delta).isoformat()


# The tests must not depend on the real calendar: "running" puts the end of
# the offer a month ahead, "ended" a day behind.
OFFER_RUNNING = {'CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT': _iso(timedelta(days=30))}
NEW_YEAR_SETTINGS = {
    **GIFT_SETTINGS,
    'TRIBUTE_CLUB_GIFT_EUR_6_ID': '160760',
    'TRIBUTE_CLUB_GIFT_EUR_6_URL': 'https://web.tribute.tg/p/FOX',
    'TRIBUTE_CLUB_GIFT_EUR_6_AMOUNT': '2775',
    'CLUB_GIFT_YOOKASSA_6_AMOUNT_KOPECKS': 300000,
}


def _ended():
    return override_settings(CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT=_iso(-timedelta(days=1)))


def _running():
    return override_settings(CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT=_iso(timedelta(days=30)))


class NewYearOfferWindowTests(TestCase):
    @override_settings(CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT='2027-01-01T00:00:00+03:00')
    def test_offer_lasts_through_december_31_moscow_time(self):
        last_second = datetime(2026, 12, 31, 23, 59, 59, tzinfo=MOSCOW)
        midnight = datetime(2027, 1, 1, 0, 0, tzinfo=MOSCOW)
        self.assertTrue(new_year_offer_active(last_second))
        self.assertFalse(new_year_offer_active(midnight))
        # 21:00 UTC on Dec 31 is already midnight in Moscow.
        self.assertFalse(new_year_offer_active(datetime(2026, 12, 31, 21, 0, tzinfo=ZoneInfo('UTC'))))
        self.assertEqual(gift_terms_on_sale(last_second), (1, 3, 6))
        self.assertEqual(gift_terms_on_sale(midnight), (1, 3))

    @override_settings(CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT='2027-01-01T00:00:00')
    def test_time_without_offset_is_moscow(self):
        self.assertTrue(new_year_offer_active(datetime(2026, 12, 31, 20, 59, tzinfo=ZoneInfo('UTC'))))
        self.assertFalse(new_year_offer_active(datetime(2026, 12, 31, 21, 0, tzinfo=ZoneInfo('UTC'))))

    @override_settings(CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT='not a date')
    def test_unreadable_end_closes_the_offer(self):
        self.assertFalse(new_year_offer_active())
        self.assertFalse(gift_term_on_sale(6))
        self.assertTrue(gift_term_on_sale(1))
        self.assertTrue(any('CLUB_GIFT_NEW_YEAR_OFFER_ENDS_AT' in e for e in club_gift_configuration_errors()))

    def test_only_known_terms_are_sold(self):
        for months in (0, 2, 4, 12, 'x', None):
            self.assertFalse(gift_term_on_sale(months), months)

    def test_months_label(self):
        self.assertEqual(
            [months_label(m) for m in (1, 3, 6, 11, 21, 22)],
            ['1 месяц', '3 месяца', '6 месяцев', '11 месяцев', '21 месяц', '22 месяца'],
        )


class _GiftFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        site, _ = Site.objects.get_or_create(id=1, defaults={'domain': 'testserver', 'name': 'test'})
        for provider, name in (('google', 'Google'), ('vk', 'VK'), ('yandex', 'Yandex')):
            app, created = SocialApp.objects.get_or_create(
                provider=provider, defaults={'name': name, 'client_id': 'test', 'secret': 'test'},
            )
            if created:
                app.sites.add(site)

    def setUp(self):
        self.purchaser = User.objects.create_user('ny-gift-buyer')
        Profile.objects.create(
            user=self.purchaser, first_name='Gift', last_name='Buyer',
            telegram_user_id=700101, telegram_username='nybuyer', telegram_verified=True,
            telegram_linked_at=timezone.now(),
        )

    def _tribute_payload(self, purchase_id, amount=2775, product_id=160760):
        return {
            'product_id': product_id,
            'product_name': 'Подарочная подписка Inter Oves — 6 месяцев',
            'amount': amount,
            'currency': 'eur',
            'telegram_user_id': 700101,
            'telegram_username': 'nybuyer',
            'purchase_id': purchase_id,
            'transaction_id': 'tx-' + purchase_id,
            'purchase_created_at': timezone.now().isoformat(),
        }

    def _webhook(self, payload):
        body = json.dumps({'name': 'new_digital_product', 'payload': payload}).encode()
        return self.client.post(
            '/tribute/webhook/', data=body, content_type='application/json',
            HTTP_TRBT_SIGNATURE=compute_webhook_signature(body, 'gift-test-key'),
        )

    def _yookassa_success(self, payment, value='3000.00'):
        return process_yookassa_gift_event('payment.succeeded', {
            'id': payment.provider_payment_id,
            'status': 'succeeded',
            'amount': {'value': value, 'currency': 'RUB'},
            'metadata': {'purpose': 'club_gift', 'gift_payment_id': str(payment.pk)},
        })

    def _paid_gift(self, months=6):
        gift, code = create_paid_gift(
            purchaser=self.purchaser, duration_months=months,
            provider=SubscriptionGift.PROVIDER_YOOKASSA, amount=300000, currency='RUB',
        )
        gift.status = SubscriptionGift.STATUS_PAID
        gift.paid_at = timezone.now()
        gift.save(update_fields=['status', 'paid_at'])
        return gift, code

    def _recipient(self, name='ny-recipient'):
        user = User.objects.create_user(name)
        Profile.objects.create(user=user, first_name='Gift', last_name='Recipient')
        return user


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class NewYearOfferPageTests(_GiftFixture):
    def test_page_shows_the_offer_first_with_struck_prices(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('Новогоднее предложение', body)
        self.assertIn('6 месяцев по цене 5', body)
        self.assertIn('Подписка в подарок на 6 месяцев', body)
        self.assertIn('3 000 ₽', body)
        self.assertIn('3 600 ₽</s>', body)
        self.assertIn('€27.75', body)
        self.assertIn('€33.30</s>', body)
        self.assertIn('ph-snowflake', body)
        # The offer comes first; one- and three-month gifts keep their prices.
        self.assertLess(body.index('на 6 месяцев'), body.index('на 1 месяц'))
        self.assertLess(body.index('на 1 месяц'), body.index('на 3 месяца'))
        self.assertIn('600 ₽', body)
        self.assertIn('1 800 ₽', body)
        self.assertIn('€5.55', body)
        self.assertIn('€16.65', body)

    def test_page_hides_the_offer_after_it_ends(self):
        with _ended():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertNotIn('Новогоднее предложение', body)
        self.assertNotIn('на 6 месяцев', body)
        self.assertIn('Подписка в подарок на 1 месяц', body)
        self.assertIn('Подписка в подарок на 3 месяца', body)

    @override_settings(TRIBUTE_CLUB_GIFT_EUR_6_ID='', TRIBUTE_CLUB_GIFT_EUR_6_URL='')
    def test_offer_shows_only_configured_providers(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('Подписка в подарок на 6 месяцев', body)
        self.assertNotIn('€27.75', body)
        self.assertIn('3 000 ₽', body)


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class NewYearYooKassaTests(_GiftFixture):
    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_six_month_checkout_is_a_one_off_3000_rub_payment(self, create):
        create.return_value = {'id': 'yk-ny-1', 'confirmation': {'confirmation_url': 'https://yookassa.test/ny/1'}}
        with _running():
            result = start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL)
        self.assertTrue(result.ok)
        request = create.call_args[0][0]
        self.assertEqual(request['amount'], {'value': '3000.00', 'currency': 'RUB'})
        self.assertIs(request['save_payment_method'], False)
        self.assertEqual(request['metadata']['months'], '6')
        payment = SubscriptionGiftPayment.objects.get()
        self.assertEqual((payment.expected_amount, payment.duration_months), (300000, 6))
        self.assertEqual(payment.gift.duration_months, 6)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_CREATED)

    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_checkout_is_refused_after_the_offer(self, create):
        with _ended():
            result = start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL)
            self.client.force_login(self.purchaser)
            response = self.client.post(reverse('new_subscription_gift_yookassa_start'), {'months': '6'})
        self.assertFalse(result.ok)
        self.assertEqual(result.http_status, 409)
        self.assertEqual(response.status_code, 409)
        self.assertIn('Новогоднее предложение закончилось', response.json()['message'])
        create.assert_not_called()
        self.assertFalse(SubscriptionGift.objects.exists())

    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_pending_checkout_is_not_reused_after_the_offer(self, create):
        create.return_value = {'id': 'yk-ny-2', 'confirmation': {'confirmation_url': 'https://yookassa.test/ny/2'}}
        with _running():
            self.assertTrue(start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL).ok)
        with _ended():
            self.assertFalse(start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL).ok)

    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_webhook_issues_one_gift_even_when_repeated_or_late(self, create):
        create.return_value = {'id': 'yk-ny-3', 'confirmation': {'confirmation_url': 'https://yookassa.test/ny/3'}}
        with _running():
            start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL)
        payment = SubscriptionGiftPayment.objects.get()
        # Paid before midnight, confirmed after: still honoured.
        with _ended():
            self.assertTrue(self._yookassa_success(payment))
            self.assertTrue(self._yookassa_success(payment))
        payment.refresh_from_db()
        gift = payment.gift
        gift.refresh_from_db()
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_SUCCEEDED)
        self.assertEqual(gift.status, SubscriptionGift.STATUS_PAID)
        self.assertEqual(SubscriptionGift.objects.count(), 1)
        self.assertEqual(
            SubscriptionGiftAdminAlertOutbox.objects.filter(
                gift=gift, alert_type=SubscriptionGiftAdminAlertOutbox.ALERT_PAID,
            ).count(),
            1,
        )
        self.assertTrue(decrypt_gift_code(gift).startswith('IO-'))

    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_wrong_amount_goes_to_manual_review(self, create):
        create.return_value = {'id': 'yk-ny-4', 'confirmation': {'confirmation_url': 'https://yookassa.test/ny/4'}}
        with _running():
            start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL)
        payment = SubscriptionGiftPayment.objects.get()
        self._yookassa_success(payment, value='2500.00')
        payment.refresh_from_db()
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_MANUAL_REVIEW)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_CREATED)


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class NewYearTributeTests(_GiftFixture):
    def test_checkout_and_webhook_pay_a_six_month_gift_once(self):
        self.client.force_login(self.purchaser)
        with _running():
            response = self.client.post(reverse('new_subscription_gift_tribute_start'), {'months': '6'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['payment_url'], 'https://web.tribute.tg/p/FOX')
        payment = SubscriptionGiftPayment.objects.get()
        self.assertEqual((payment.expected_amount, payment.currency, payment.duration_months), (2775, 'EUR', 6))

        payload = self._tribute_payload('ny-purchase-1')
        self.assertEqual(self._webhook(payload).status_code, 200)
        self.assertEqual(self._webhook(payload).status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_SUCCEEDED)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_PAID)
        self.assertEqual(SubscriptionGift.objects.count(), 1)
        self.assertEqual(SubscriptionGiftPayment.objects.count(), 1)

    def test_checkout_is_refused_after_the_offer(self):
        with _ended():
            result = start_tribute_gift(user=self.purchaser, months=6)
        self.assertFalse(result.ok)
        self.assertEqual(result.http_status, 409)
        self.assertFalse(SubscriptionGiftPayment.objects.exists())

    def test_product_stays_known_after_the_offer_for_late_webhooks(self):
        with _ended():
            self.assertIn(160760, club_gift_products_by_id())
            # A direct purchase of the public product after the offer is paid
            # money: the buyer still gets the gift, never a lost payment.
            self.assertTrue(process_tribute_gift_purchase(self._tribute_payload('ny-direct-1')))
            self.assertTrue(process_tribute_gift_purchase(self._tribute_payload('ny-direct-1')))
        payment = SubscriptionGiftPayment.objects.get(purchase_id='ny-direct-1')
        self.assertEqual(payment.gift.duration_months, 6)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_PAID)
        self.assertEqual(SubscriptionGift.objects.count(), 1)

    def test_wrong_amount_holds_the_gift_for_review(self):
        with _running():
            start_tribute_gift(user=self.purchaser, months=6)
        process_tribute_gift_purchase(self._tribute_payload('ny-cheap', amount=2000))
        payment = SubscriptionGiftPayment.objects.get()
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_MANUAL_REVIEW)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_CREATED)


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class NewYearConfigTests(TestCase):
    def test_six_month_product_is_optional(self):
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_6_ID='', TRIBUTE_CLUB_GIFT_EUR_6_URL=''):
            self.assertEqual(club_gift_configuration_errors(), [])

    def test_six_month_product_must_be_valid_and_distinct(self):
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_6_URL='https://example.com/p/x'):
            self.assertTrue(any('EUR_6' in e for e in club_gift_configuration_errors()))
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_6_ID='160751'):
            self.assertIn('Tribute club gift product IDs must be different', club_gift_configuration_errors())
        self.assertEqual(club_gift_configuration_errors(), [])


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class SixMonthGiftClaimTests(_GiftFixture):
    def test_claim_adds_six_calendar_months(self):
        gift, code = self._paid_gift()
        recipient = self._recipient()
        before = timezone.now()
        claimed, entitlement = claim_gift(code=code, user=recipient)
        self.assertEqual(claimed.status, SubscriptionGift.STATUS_CLAIMED)
        self.assertGreaterEqual(entitlement.starts_at, before)
        self.assertEqual(entitlement.ends_at, add_calendar_months(entitlement.starts_at, 6))

    def test_claim_extends_an_active_subscription_without_cancelling_renewal(self):
        recipient = self._recipient()
        paid_until = timezone.now() + timedelta(days=10)
        ClubSubscription.objects.create(
            user=recipient, provider=ClubSubscription.PROVIDER_YOOKASSA,
            status=ClubSubscription.STATUS_ACTIVE, auto_renew=True,
            paid_until=paid_until, next_charge_at=paid_until,
        )
        gift, code = self._paid_gift()
        _claimed, entitlement = claim_gift(code=code, user=recipient)
        subscription = ClubSubscription.objects.get(user=recipient)
        self.assertEqual(entitlement.starts_at, paid_until)
        self.assertEqual(subscription.paid_until, add_calendar_months(paid_until, 6))
        self.assertTrue(subscription.auto_renew)
        self.assertEqual(subscription.next_charge_at, subscription.paid_until)

    def test_code_works_once(self):
        _gift, code = self._paid_gift()
        claim_gift(code=code, user=self._recipient('first'))
        with self.assertRaisesMessage(ValueError, 'уже использован'):
            claim_gift(code=code, user=self._recipient('second'))
        self.assertEqual(ClubEntitlement.objects.count(), 1)

    def test_code_bought_during_the_offer_works_after_it(self):
        _gift, code = self._paid_gift()
        with _ended():
            claimed, entitlement = claim_gift(code=code, user=self._recipient())
        self.assertEqual(claimed.status, SubscriptionGift.STATUS_CLAIMED)
        self.assertEqual(entitlement.ends_at, add_calendar_months(entitlement.starts_at, 6))

    def test_older_one_and_three_month_codes_still_work(self):
        for months, name in ((1, 'old-one'), (3, 'old-three')):
            _gift, code = self._paid_gift(months)
            with _ended():
                _claimed, entitlement = claim_gift(code=code, user=self._recipient(name))
            self.assertEqual(entitlement.ends_at, add_calendar_months(entitlement.starts_at, months))


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING)
class GiftCardEndpointTests(_GiftFixture):
    def _card(self, gift, user=None):
        self.client.force_login(user or self.purchaser)
        return self.client.post(reverse('new_subscription_gift_card', args=[gift.pk]))

    def test_card_data_for_a_paid_gift(self):
        gift, code = self._paid_gift()
        with _running():
            response = self._card(gift)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        data = response.json()
        self.assertEqual(data['code'], code)
        self.assertEqual((data['months'], data['duration_label']), (6, '6 месяцев'))
        self.assertEqual(data['activation_url'], 'https://interoves.com/subscription/activate/#' + code)
        self.assertEqual(data['qr'], qr_rows(data['activation_url']))
        self.assertEqual(len(data['qr']), len(data['qr'][0]))
        self.assertEqual(data['templates'], ['new_year', 'universal'])
        self.assertEqual(data['default_template'], 'new_year')
        self.assertTrue(data['expires_label'])
        self.assertNotIn('amount', data)
        self.assertNotIn('300000', response.content.decode())

    def test_making_cards_never_touches_the_gift(self):
        gift, _code = self._paid_gift()
        before = SubscriptionGift.objects.values().get(pk=gift.pk)
        for _ in range(3):
            self.assertEqual(self._card(gift).status_code, 200)
        self.assertEqual(SubscriptionGift.objects.count(), 1)
        self.assertEqual(SubscriptionGift.objects.values().get(pk=gift.pk), before)
        self.assertFalse(ClubEntitlement.objects.exists())

    def test_only_the_purchaser_of_a_paid_unused_gift_gets_a_card(self):
        gift, code = self._paid_gift()
        self.assertEqual(self._card(gift, self._recipient('stranger')).status_code, 404)
        unpaid, _ = create_paid_gift(
            purchaser=self.purchaser, duration_months=6,
            provider=SubscriptionGift.PROVIDER_YOOKASSA, amount=300000, currency='RUB',
        )
        self.assertEqual(self._card(unpaid).status_code, 404)
        claim_gift(code=code, user=self._recipient('claimer'))
        self.assertEqual(self._card(gift).status_code, 404)
        self.client.logout()
        response = self.client.post(reverse('new_subscription_gift_card', args=[unpaid.pk]))
        self.assertEqual(response.status_code, 302)

    def test_new_year_card_stays_for_gifts_bought_during_the_offer(self):
        gift, _code = self._paid_gift()
        # Bought before the (moved) end of the offer.
        SubscriptionGift.objects.filter(pk=gift.pk).update(created_at=timezone.now() - timedelta(days=2))
        with _ended():
            data = self._card(gift).json()
        self.assertEqual(data['templates'], ['new_year', 'universal'])
        self.assertEqual(data['default_template'], 'universal')

    def test_gift_bought_after_the_offer_gets_the_universal_card(self):
        with _ended():
            gift, _code = self._paid_gift(3)
            templates, default = card_templates(gift)
        self.assertEqual((templates, default), (['universal'], 'universal'))

    def test_purchased_gift_list_offers_the_card_without_the_code(self):
        gift, code = self._paid_gift()
        self.client.force_login(self.purchaser)
        body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('Создать открытку', body)
        self.assertIn(reverse('new_subscription_gift_card', args=[gift.pk]), body)
        self.assertIn('id="new-gift-card-modal"', body)
        self.assertIn('js/gift_card.js', body)
        self.assertNotIn(code, body)

    def test_activation_url_keeps_the_code_in_the_fragment(self):
        url = activation_url('IO-ABCD-EFGH')
        self.assertEqual(url.split('#', 1), ['https://interoves.com/subscription/activate/', 'IO-ABCD-EFGH'])


@override_settings(**NEW_YEAR_SETTINGS, **OFFER_RUNNING, YANDEX_METRIKA_COUNTER_ID=12345)
class GiftActivationPageTests(_GiftFixture):
    def test_page_loads_no_analytics_and_activates_nothing(self):
        gift, _code = self._paid_gift()
        recipient = self._recipient()
        self.client.force_login(recipient)
        response = self.client.get('/subscription/activate/')
        body = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('mc.yandex.ru/watch/', body)
        self.assertNotIn('12345', body)
        self.assertIn('Активировать подарок', body)
        self.assertIn(reverse('new_subscription_claim_gift'), body)
        self.assertIn('noindex', body)
        # A no-referrer policy makes browsers send «Origin: null» with the
        # form, and Django's CSRF check then refuses the activation.
        self.assertNotIn('no-referrer', body)
        gift.refresh_from_db()
        self.assertEqual(gift.status, SubscriptionGift.STATUS_PAID)
        self.assertFalse(ClubEntitlement.objects.exists())

    def test_guest_is_asked_to_sign_in(self):
        body = self.client.get('/subscription/activate/').content.decode()
        self.assertIn('Войти, чтобы активировать', body)
        self.assertNotIn('name="code"', body)

    def test_explicit_confirmation_activates_the_gift(self):
        gift, code = self._paid_gift()
        recipient = self._recipient()
        self.client.force_login(recipient)
        response = self.client.post(reverse('new_subscription_claim_gift'), {'code': code})
        self.assertEqual(response.status_code, 302)
        gift.refresh_from_db()
        self.assertEqual(gift.status, SubscriptionGift.STATUS_CLAIMED)
        self.assertEqual(gift.claimed_by, recipient)
