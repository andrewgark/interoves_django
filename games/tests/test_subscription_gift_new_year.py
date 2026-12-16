"""New Year gift prices (six months for the price of four) and gift cards."""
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
    'TRIBUTE_CLUB_GIFT_EUR_6_AMOUNT': '2220',
    'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID': '160770',
    'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL': 'https://web.tribute.tg/p/FNA',
    'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_AMOUNT': '510',
    'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_ID': '160771',
    'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_URL': 'https://web.tribute.tg/p/FNB',
    'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_AMOUNT': '1390',
    'CLUB_GIFT_YOOKASSA_6_AMOUNT_KOPECKS': 240000,
    'CLUB_GIFT_YOOKASSA_1_NEW_YEAR_AMOUNT_KOPECKS': 55000,
    'CLUB_GIFT_YOOKASSA_3_NEW_YEAR_AMOUNT_KOPECKS': 150000,
    **OFFER_RUNNING,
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

    def _tribute_payload(self, purchase_id, amount=2220, product_id=160760):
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

    def _yookassa_success(self, payment, value='2400.00'):
        return process_yookassa_gift_event('payment.succeeded', {
            'id': payment.provider_payment_id,
            'status': 'succeeded',
            'amount': {'value': value, 'currency': 'RUB'},
            'metadata': {'purpose': 'club_gift', 'gift_payment_id': str(payment.pk)},
        })

    def _paid_gift(self, months=6):
        gift, code = create_paid_gift(
            purchaser=self.purchaser, duration_months=months,
            provider=SubscriptionGift.PROVIDER_YOOKASSA, amount=240000, currency='RUB',
        )
        gift.status = SubscriptionGift.STATUS_PAID
        gift.paid_at = timezone.now()
        gift.save(update_fields=['status', 'paid_at'])
        return gift, code

    def _recipient(self, name='ny-recipient'):
        user = User.objects.create_user(name)
        Profile.objects.create(user=user, first_name='Gift', last_name='Recipient')
        return user


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearOfferPageTests(_GiftFixture):
    def test_page_shows_new_year_prices_against_full_prices(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('Новогоднее предложение', body)
        self.assertIn('6 месяцев по цене 4', body)
        self.assertIn('Подписка в подарок на 6 месяцев', body)
        self.assertIn('ph-snowflake', body)
        # Full price = the regular month times the term; discounts per provider.
        for was, now, off in (
            ('600 ₽', '550 ₽', 8), ('1 800 ₽', '1 500 ₽', 17), ('3 600 ₽', '2 400 ₽', 33),
            ('€5.55', '€5.10', 8), ('€16.65', '€13.90', 17), ('€33.30', '€22.20', 33),
        ):
            self.assertIn('{}</s> {} <span class="new-sub-offer__off">−{}%</span>'.format(was, now, off), body)
        # The six months come first.
        self.assertLess(body.index('на 6 месяцев'), body.index('на 1 месяц'))
        self.assertLess(body.index('на 1 месяц'), body.index('на 3 месяца'))

    def test_page_shows_regular_prices_after_the_offer(self):
        with _ended():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertNotIn('Новогоднее предложение', body)
        self.assertNotIn('на 6 месяцев', body)
        self.assertNotIn('new-sub-offer__was', body)
        self.assertNotIn('new-sub-offer__off', body)
        for price in ('600 ₽', '1 800 ₽', '€5.55', '€16.65'):
            self.assertIn(price, body)
        self.assertNotIn('550 ₽', body)
        self.assertNotIn('€5.10', body)

    @override_settings(TRIBUTE_CLUB_GIFT_EUR_6_ID='', TRIBUTE_CLUB_GIFT_EUR_6_URL='')
    def test_offer_shows_only_configured_providers(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('Подписка в подарок на 6 месяцев', body)
        self.assertNotIn('€22.20', body)
        self.assertIn('2 400 ₽', body)

    @override_settings(
        TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID='', TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL='',
    )
    def test_without_a_new_year_product_the_regular_one_is_sold_repriced(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('€5.55</s> €5.10 <span class="new-sub-offer__off">−8%</span>', body)


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearPricesCheckoutTests(_GiftFixture):
    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_yookassa_charges_the_price_of_the_moment_and_keeps_it(self, create):
        create.side_effect = lambda payload, key: {
            'id': 'yk-' + key[:8], 'confirmation': {'confirmation_url': 'https://yookassa.test/' + key[:8]},
        }
        with _running():
            started = start_yookassa_gift(user=self.purchaser, months=1, return_url=RETURN_URL)
        self.assertEqual(create.call_args[0][0]['amount'], {'value': '550.00', 'currency': 'RUB'})
        payment = SubscriptionGiftPayment.objects.get(pk=started.payment.pk)
        payment.provider_payment_id = 'yk-late'
        payment.save(update_fields=['provider_payment_id'])
        with _ended():
            # A checkout started at 550 ₽ is not reused at the new price...
            again = start_yookassa_gift(user=self.purchaser, months=1, return_url=RETURN_URL)
            self.assertNotEqual(again.payment.pk, payment.pk)
            self.assertEqual(create.call_args[0][0]['amount'], {'value': '600.00', 'currency': 'RUB'})
            # ...but its late confirmation still pays the gift at 550 ₽.
            self._yookassa_success(payment, value='550.00')
        payment.refresh_from_db()
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_SUCCEEDED)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_PAID)

    def test_tribute_sells_the_new_year_product_and_honours_it_after_the_end(self):
        with _running():
            started = start_tribute_gift(user=self.purchaser, months=3)
        self.assertEqual(started.payment_url, 'https://web.tribute.tg/p/FNB')
        self.assertEqual(started.payment.expected_amount, 1390)
        with _ended():
            later = start_tribute_gift(user=self.purchaser, months=3)
            self.assertEqual(later.payment_url, 'https://web.tribute.tg/p/FOL')
            self.assertNotEqual(later.payment.pk, started.payment.pk)
            self.assertIn(160771, club_gift_products_by_id())
            payload = dict(self._tribute_payload('ny-3m', amount=1390, product_id=160771),
                           product_name='Подарочная подписка Inter Oves — 3 месяца, новогодняя цена')
            self.assertEqual(self._webhook(payload).status_code, 200)
        first = SubscriptionGiftPayment.objects.get(pk=started.payment.pk)
        second = SubscriptionGiftPayment.objects.get(pk=later.payment.pk)
        # The purchase lands on the checkout started with the same product.
        self.assertEqual(first.status, SubscriptionGiftPayment.STATUS_SUCCEEDED)
        self.assertEqual(second.status, SubscriptionGiftPayment.STATUS_PENDING)

    def test_new_year_products_are_optional_but_validated(self):
        with override_settings(
            TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID='', TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL='',
            TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_ID='', TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_URL='',
        ):
            self.assertEqual(club_gift_configuration_errors(), [])
        # A term may reuse its own product for the New Year price, never another term's.
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID='160748',
                               TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL='https://web.tribute.tg/p/FOI'):
            self.assertEqual(club_gift_configuration_errors(), [])
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID='160751'):
            self.assertIn('Tribute club gift product IDs must be different', club_gift_configuration_errors())
        with override_settings(TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_URL='https://example.com/p/x'):
            self.assertIn(
                'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR has an invalid ID, URL, or amount',
                club_gift_configuration_errors(),
            )


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearPricesAreForGiftsOnlyTests(_GiftFixture):
    def test_own_subscription_and_renewals_keep_regular_prices(self):
        from games.club.billing.yookassa.club import (
            AMOUNT_INTRO_KOPECKS,
            AMOUNT_MONTHLY_KOPECKS,
            initial_monthly_amount_kopecks,
        )

        with _running():
            self.assertEqual(initial_monthly_amount_kopecks(None), AMOUNT_INTRO_KOPECKS)
            self.assertEqual((AMOUNT_INTRO_KOPECKS, AMOUNT_MONTHLY_KOPECKS), (42000, 60000))
            body = self.client.get(reverse('new_subscription')).content.decode()
        own = body[:body.index('id="gift"')]
        self.assertIn('420 ₽', own)
        self.assertIn('Затем 600 ₽', own)
        self.assertNotIn('new-sub-offer__off', own)
        self.assertNotIn('new-sub-offer__was', own)


# What production runs: the one- and three-month products were repriced in
# Tribute for the holidays, with no separate New Year products.
REPRICED_SETTINGS = {
    **NEW_YEAR_SETTINGS,
    'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_ID': '', 'TRIBUTE_CLUB_GIFT_EUR_1_NEW_YEAR_URL': '',
    'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_ID': '', 'TRIBUTE_CLUB_GIFT_EUR_3_NEW_YEAR_URL': '',
}


@override_settings(**REPRICED_SETTINGS)
class RepricedTributeProductTests(_GiftFixture):
    def _one_month(self, purchase_id, amount):
        return dict(self._tribute_payload(purchase_id, amount=amount, product_id=160748),
                    product_name='Подарочная подписка Inter Oves — 1 месяц')

    def test_checkout_sells_the_regular_product_at_the_new_year_price(self):
        self.assertEqual(club_gift_configuration_errors(), [])
        with _running():
            started = start_tribute_gift(user=self.purchaser, months=1)
            self.assertEqual((started.payment_url, started.payment.expected_amount),
                             ('https://web.tribute.tg/p/FOI', 510))
            self.assertEqual(self._webhook(self._one_month('rp-1', 510)).status_code, 200)
        payment = SubscriptionGiftPayment.objects.get(pk=started.payment.pk)
        self.assertEqual(payment.status, SubscriptionGiftPayment.STATUS_SUCCEEDED)
        self.assertEqual(payment.gift.status, SubscriptionGift.STATUS_PAID)

    def test_both_prices_are_honoured_on_either_side_of_midnight(self):
        self.assertEqual(club_gift_products_by_id()[160748].accepted_amounts, frozenset({555, 510}))
        with _ended():
            # The product still costs €5.10 in Tribute until it is repriced back.
            self.assertEqual(self._webhook(self._one_month('rp-late', 510)).status_code, 200)
            started = start_tribute_gift(user=self.purchaser, months=1)
            self.assertEqual(started.payment.expected_amount, 555)
            self.assertEqual(self._webhook(self._one_month('rp-regular', 555)).status_code, 200)
        self.assertEqual(
            sorted(SubscriptionGiftPayment.objects.filter(
                status=SubscriptionGiftPayment.STATUS_SUCCEEDED,
            ).values_list('expected_amount', flat=True)),
            [510, 555],
        )
        self.assertEqual(SubscriptionGiftPayment.objects.get(pk=started.payment.pk).status,
                         SubscriptionGiftPayment.STATUS_SUCCEEDED)

    def test_a_third_price_still_goes_to_review(self):
        with _running():
            started = start_tribute_gift(user=self.purchaser, months=1)
            self._webhook(self._one_month('rp-odd', 499))
        self.assertEqual(SubscriptionGiftPayment.objects.get(pk=started.payment.pk).status,
                         SubscriptionGiftPayment.STATUS_MANUAL_REVIEW)


class GiftPriceMathTests(TestCase):
    def test_discounts_round_half_up(self):
        from games.club.billing.gifts.catalog import discount_percent, price_in_months

        self.assertEqual([discount_percent(60000, 55000), discount_percent(180000, 150000),
                          discount_percent(360000, 240000)], [8, 17, 33])
        self.assertEqual([discount_percent(555, 510), discount_percent(1665, 1390),
                          discount_percent(3330, 2220)], [8, 17, 33])
        self.assertEqual(discount_percent(60000, 60000), 0)
        self.assertEqual((price_in_months(240000, 60000), price_in_months(2220, 555)), (4, 4))
        self.assertIsNone(price_in_months(250000, 60000))


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearGiftPromoPlacementTests(_GiftFixture):
    def test_gift_block_is_open_and_dressed_while_the_offer_runs(self):
        with _running():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('<details id="gift" class="new-sub-gift-details new-sub-gift-details--new-year" open>', body)
        with _ended():
            body = self.client.get(reverse('new_subscription')).content.decode()
        self.assertIn('<details id="gift" class="new-sub-gift-details" open>', body)

    def test_hub_banner_while_six_months_can_be_bought(self):
        with _running():
            body = self.client.get('/').content.decode()
        self.assertIn('class="new-hub-gift-banner" href="/subscription/?gift=1#gift"', body)
        self.assertIn('на НГ весь архив игр', body)
        with _ended():
            body = self.client.get('/').content.decode()
        self.assertNotIn('new-hub-gift-banner', body)

    @override_settings(TRIBUTE_CLUB_GIFT_EUR_6_ID='', TRIBUTE_CLUB_GIFT_EUR_6_URL='', CLUB_GIFT_YOOKASSA_6_AMOUNT_KOPECKS='0')
    def test_no_hub_banner_when_no_provider_sells_six_months(self):
        with _running():
            body = self.client.get('/').content.decode()
        self.assertNotIn('new-hub-gift-banner', body)


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearYooKassaTests(_GiftFixture):
    @patch('games.club.billing.gifts.payments.Payment.create')
    def test_six_month_checkout_is_a_one_off_2400_rub_payment(self, create):
        create.return_value = {'id': 'yk-ny-1', 'confirmation': {'confirmation_url': 'https://yookassa.test/ny/1'}}
        with _running():
            result = start_yookassa_gift(user=self.purchaser, months=6, return_url=RETURN_URL)
        self.assertTrue(result.ok)
        request = create.call_args[0][0]
        self.assertEqual(request['amount'], {'value': '2400.00', 'currency': 'RUB'})
        self.assertIs(request['save_payment_method'], False)
        self.assertEqual(request['metadata']['months'], '6')
        payment = SubscriptionGiftPayment.objects.get()
        self.assertEqual((payment.expected_amount, payment.duration_months), (240000, 6))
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


@override_settings(**NEW_YEAR_SETTINGS)
class NewYearTributeTests(_GiftFixture):
    def test_checkout_and_webhook_pay_a_six_month_gift_once(self):
        self.client.force_login(self.purchaser)
        with _running():
            response = self.client.post(reverse('new_subscription_gift_tribute_start'), {'months': '6'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['payment_url'], 'https://web.tribute.tg/p/FOX')
        payment = SubscriptionGiftPayment.objects.get()
        self.assertEqual((payment.expected_amount, payment.currency, payment.duration_months), (2220, 'EUR', 6))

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


@override_settings(**NEW_YEAR_SETTINGS)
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


@override_settings(**NEW_YEAR_SETTINGS)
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


@override_settings(**NEW_YEAR_SETTINGS)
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
        self.assertNotIn('240000', response.content.decode())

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
            provider=SubscriptionGift.PROVIDER_YOOKASSA, amount=240000, currency='RUB',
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


@override_settings(**NEW_YEAR_SETTINGS, YANDEX_METRIKA_COUNTER_ID=12345)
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
