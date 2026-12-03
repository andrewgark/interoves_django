"""ru.interoves.com sends page views from outside Russia to interoves.com."""
import time

from django.test import Client, TestCase, override_settings

from games.site.http.middleware.geo_redirect import BOUNCE_COOKIE_NAME
from games.tests.test_site_version import ALB, DE_CLIENT, GATEWAY, GEO, RU_CLIENT, _geo
from games.tests.test_yandex_auth import _ensure_login_modal_deps

RU_HOST = 'ru.interoves.com'
NAVIGATE = {'HTTP_SEC_FETCH_MODE': 'navigate', 'HTTP_SEC_FETCH_DEST': 'document'}


@override_settings(
    SHARED_COOKIE_DOMAIN='interoves.com',
    ALLOWED_HOSTS=['interoves.com', 'ru.interoves.com', 'testserver'],
)
class GeoRedirectTests(TestCase):
    def setUp(self):
        _ensure_login_modal_deps()
        self.client = Client()

    def get(self, path='/about/', client_ip=DE_CLIENT, host=RU_HOST, headers=NAVIGATE, **extra):
        with _geo(GEO):
            return self.client.get(
                path,
                HTTP_HOST=host,
                HTTP_X_FORWARDED_FOR=f'{client_ip}, {GATEWAY}, {ALB}',
                **headers,
                **extra,
            )

    def assert_served_here(self, response):
        self.assertNotEqual(response.get('Location', '').split('/')[2:3], ['interoves.com'])

    def test_visitor_outside_russia_goes_to_interoves_com(self):
        response = self.get('/about/?tab=rules')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://interoves.com/about/?tab=rules')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        cookie = response.cookies[BOUNCE_COOKIE_NAME]
        self.assertEqual(cookie['domain'], 'interoves.com')
        self.assertTrue(cookie['httponly'])

    def test_visitor_from_russia_stays(self):
        self.assert_served_here(self.get(client_ip=RU_CLIENT))

    def test_unknown_country_stays(self):
        self.assert_served_here(self.get(client_ip='8.8.4.4'))

    def test_interoves_com_is_never_redirected_here(self):
        with _geo(GEO):
            response = self.client.get('/about/', HTTP_HOST='interoves.com', HTTP_CF_IPCOUNTRY='DE', **NAVIGATE)
        self.assertNotIn(BOUNCE_COOKIE_NAME, response.cookies)

    def test_only_page_navigations(self):
        self.assert_served_here(self.get(headers={'HTTP_SEC_FETCH_MODE': 'cors', 'HTTP_SEC_FETCH_DEST': 'empty'}))
        self.assert_served_here(self.get(headers={'HTTP_SEC_FETCH_MODE': 'navigate', 'HTTP_SEC_FETCH_DEST': 'iframe'}))
        self.assert_served_here(self.get(headers={'HTTP_ACCEPT': 'application/json'}))
        self.assertEqual(self.get(headers={'HTTP_ACCEPT': 'text/html,*/*'}).status_code, 302)

    def test_post_stays(self):
        with _geo(GEO):
            response = self.client.post(
                '/about/', HTTP_HOST=RU_HOST, HTTP_X_FORWARDED_FOR=f'{DE_CLIENT}, {GATEWAY}, {ALB}', **NAVIGATE,
            )
        self.assertNotIn(BOUNCE_COOKIE_NAME, response.cookies)

    def test_host_bound_routes_and_queries_stay(self):
        self.assertNotIn(BOUNCE_COOKIE_NAME, self.get('/accounts/login/').cookies)
        self.assertNotIn(BOUNCE_COOKIE_NAME, self.get('/pay/').cookies)
        self.assertNotIn(BOUNCE_COOKIE_NAME, self.get('/about/?state=abc').cookies)

    def test_saved_choice_of_ru_stays(self):
        self.client.cookies['interoves_site_version'] = f'chosen:ru:{int(time.time())}'
        self.assert_served_here(self.get())
        self.client.cookies['interoves_site_version'] = f'stayed:ru:{int(time.time())}'
        self.assert_served_here(self.get())

    def test_no_second_redirect_after_a_bounce(self):
        self.assertEqual(self.get().status_code, 302)
        self.assertIn(BOUNCE_COOKIE_NAME, self.client.cookies)
        self.assert_served_here(self.get())
