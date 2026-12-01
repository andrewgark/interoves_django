"""Login and guest identity shared by interoves.com and ru.interoves.com."""

import asyncio
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings

from games.ops.analytics.identity import (
    ANON_COOKIE_NAME,
    ANON_SIG_COOKIE_NAME,
    LEGACY_ANON_COOKIE_NAME,
    LEGACY_ANON_SIG_COOKIE_NAME,
    new_anonymous_key,
    sign_anon_key,
)
from games.site.http.middleware.shared_cookies import (
    LEGACY_SESSION_COOKIE_NAME,
    LegacySessionCookieASGIMiddleware,
)

SESSION = 'interoves_session'
# Cheap path through the whole middleware stack (it only redirects).
PATH = '/accounts/login/'
PROD_LIKE = dict(
    SHARED_COOKIE_DOMAIN='interoves.com',
    ALLOWED_HOSTS=['interoves.com', 'ru.interoves.com', 'testserver'],
)


@override_settings(**PROD_LIKE)
class SharedCookieTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('shared-cookie-user', password='x')
        self.client = Client()

    def _logged_in_session_key(self):
        other = Client()
        other.force_login(self.user)
        return other.cookies[SESSION].value

    def _anonymous_session_key(self):
        from importlib import import_module

        store = import_module(settings.SESSION_ENGINE).SessionStore()
        store['anything'] = 1
        store.create()
        return store.session_key

    def history_for(self, played_key):
        return patch(
            'games.site.http.middleware.shared_cookies.unsigned_legacy_key_has_history',
            side_effect=lambda key: key == played_key,
        )

    def get(self, host='interoves.com'):
        return self.client.get(PATH, HTTP_HOST=host)

    def assert_legacy_deleted(self, response, name):
        morsel = response.cookies[name]
        self.assertEqual(morsel.value, '')
        self.assertEqual(morsel['max-age'], 0)
        self.assertEqual(morsel['domain'], '')

    def test_session_cookie_name(self):
        self.assertEqual(settings.SESSION_COOKIE_NAME, SESSION)

    def test_legacy_session_is_adopted_and_shared(self):
        key = self._logged_in_session_key()
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = key
        response = self.get()
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertEqual(response.cookies[SESSION].value, key)
        self.assertEqual(response.cookies[SESSION]['domain'], 'interoves.com')
        self.assertTrue(response.cookies[SESSION]['httponly'])
        self.assert_legacy_deleted(response, LEGACY_SESSION_COOKIE_NAME)

    def test_shared_session_works_on_the_other_host(self):
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = self._logged_in_session_key()
        self.get('interoves.com')
        del self.client.cookies[LEGACY_SESSION_COOKIE_NAME]
        response = self.get('ru.interoves.com')
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_signed_in_legacy_session_beats_a_guest_session(self):
        key = self._logged_in_session_key()
        self.client.cookies[SESSION] = self._anonymous_session_key()
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = key
        response = self.get('ru.interoves.com')
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertEqual(response.cookies[SESSION].value, key)
        self.assert_legacy_deleted(response, LEGACY_SESSION_COOKIE_NAME)

    def test_signed_in_shared_session_is_kept(self):
        other = User.objects.create_user('other-user', password='x')
        legacy_client = Client()
        legacy_client.force_login(other)
        self.client.cookies[SESSION] = self._logged_in_session_key()
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = legacy_client.cookies[SESSION].value
        response = self.get()
        self.assertEqual(response.wsgi_request.user, self.user)
        self.assert_legacy_deleted(response, LEGACY_SESSION_COOKIE_NAME)

    def test_expired_legacy_session_is_only_deleted(self):
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = 'x' * 32
        response = self.get()
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertNotEqual(response.cookies.get(SESSION) and response.cookies[SESSION].value, 'x' * 32)
        self.assert_legacy_deleted(response, LEGACY_SESSION_COOKIE_NAME)

    def test_legacy_guest_identity_is_adopted_and_shared(self):
        key = new_anonymous_key()
        self.client.cookies[LEGACY_ANON_COOKIE_NAME] = key
        self.client.cookies[LEGACY_ANON_SIG_COOKIE_NAME] = sign_anon_key(key)
        response = self.get()
        self.assertEqual(response.cookies[ANON_COOKIE_NAME].value, key)
        self.assertEqual(response.cookies[ANON_SIG_COOKIE_NAME].value, sign_anon_key(key))
        for name in (ANON_COOKIE_NAME, ANON_SIG_COOKIE_NAME):
            self.assertEqual(response.cookies[name]['domain'], 'interoves.com')
        self.assertFalse(response.cookies[ANON_COOKIE_NAME]['httponly'])
        self.assertTrue(response.cookies[ANON_SIG_COOKIE_NAME]['httponly'])
        self.assert_legacy_deleted(response, LEGACY_ANON_COOKIE_NAME)
        self.assert_legacy_deleted(response, LEGACY_ANON_SIG_COOKIE_NAME)

    def test_legacy_guest_with_history_beats_a_fresh_shared_guest(self):
        fresh, played = new_anonymous_key(), new_anonymous_key()
        self.client.cookies[ANON_COOKIE_NAME] = fresh
        self.client.cookies[ANON_SIG_COOKIE_NAME] = sign_anon_key(fresh)
        self.client.cookies[LEGACY_ANON_COOKIE_NAME] = played
        self.client.cookies[LEGACY_ANON_SIG_COOKIE_NAME] = sign_anon_key(played)
        with self.history_for(played):
            response = self.get('ru.interoves.com')
        self.assertEqual(response.cookies[ANON_COOKIE_NAME].value, played)
        self.assert_legacy_deleted(response, LEGACY_ANON_COOKIE_NAME)

    def test_shared_guest_is_kept_over_a_legacy_one_without_history(self):
        shared, legacy = new_anonymous_key(), new_anonymous_key()
        self.client.cookies[ANON_COOKIE_NAME] = shared
        self.client.cookies[ANON_SIG_COOKIE_NAME] = sign_anon_key(shared)
        self.client.cookies[LEGACY_ANON_COOKIE_NAME] = legacy
        self.client.cookies[LEGACY_ANON_SIG_COOKIE_NAME] = sign_anon_key(legacy)
        response = self.get()
        self.assertNotIn(ANON_COOKIE_NAME, response.cookies)
        self.assert_legacy_deleted(response, LEGACY_ANON_COOKIE_NAME)
        self.assert_legacy_deleted(response, LEGACY_ANON_SIG_COOKIE_NAME)

    def test_forged_legacy_guest_does_not_replace_the_shared_one(self):
        shared, legacy = new_anonymous_key(), new_anonymous_key()
        self.client.cookies[ANON_COOKIE_NAME] = shared
        self.client.cookies[ANON_SIG_COOKIE_NAME] = sign_anon_key(shared)
        self.client.cookies[LEGACY_ANON_COOKIE_NAME] = legacy
        self.client.cookies[LEGACY_ANON_SIG_COOKIE_NAME] = 'forged'
        with self.history_for(legacy):
            response = self.get()
        self.assertNotIn(ANON_COOKIE_NAME, response.cookies)

    def test_equal_values_skip_the_lookups(self):
        key = self._logged_in_session_key()
        guest = new_anonymous_key()
        self.client.cookies[SESSION] = key
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = key
        self.client.cookies[ANON_COOKIE_NAME] = guest
        self.client.cookies[LEGACY_ANON_COOKIE_NAME] = guest
        with patch('games.site.http.middleware.shared_cookies._session_user_id') as session_lookup, \
                patch('games.site.http.middleware.shared_cookies._key_has_history') as history:
            response = self.get()
        session_lookup.assert_not_called()
        history.assert_not_called()
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assert_legacy_deleted(response, LEGACY_SESSION_COOKIE_NAME)
        self.assert_legacy_deleted(response, LEGACY_ANON_COOKIE_NAME)

    def test_new_visitor_gets_shared_cookies(self):
        response = self.get('ru.interoves.com')
        self.assertEqual(response.cookies[ANON_COOKIE_NAME]['domain'], 'interoves.com')
        self.assertNotIn(LEGACY_ANON_COOKIE_NAME, response.cookies)

    def test_other_hosts_keep_host_only_cookies(self):
        key = self._logged_in_session_key()
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = key
        response = self.get('testserver')
        self.assertEqual(response.cookies[SESSION].value, key)
        self.assertEqual(response.cookies[SESSION]['domain'], '')
        self.assertEqual(response.cookies[ANON_COOKIE_NAME]['domain'], '')

    def test_static_paths_are_untouched(self):
        self.client.cookies[LEGACY_SESSION_COOKIE_NAME] = self._logged_in_session_key()
        response = self.client.get('/robots.txt', HTTP_HOST='interoves.com')
        self.assertNotIn(LEGACY_SESSION_COOKIE_NAME, response.cookies)
        self.assertNotIn(SESSION, response.cookies)


class LegacySessionCookieASGITests(SimpleTestCase):
    def run_scope(self, cookies):
        seen = {}

        async def inner(scope, receive, send):
            seen.update(scope['cookies'])

        asyncio.run(LegacySessionCookieASGIMiddleware(inner)({'cookies': cookies}, None, None))
        return seen

    def test_legacy_session_is_accepted(self):
        self.assertEqual(self.run_scope({'sessionid': 'old'})[SESSION], 'old')

    def test_shared_session_wins(self):
        self.assertEqual(self.run_scope({'sessionid': 'old', SESSION: 'new'})[SESSION], 'new')
