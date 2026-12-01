"""One login and one guest identity for interoves.com and ru.interoves.com.

A Cloudflare Redirect Rule sends visitors from Russia from interoves.com to
ru.interoves.com (infra/ru-proxy/README.md), so the session and the anonymous
identity must be readable on both hosts: their cookies are written for
``settings.SHARED_COOKIE_DOMAIN`` (the parent domain) whenever the request
host is under it, and stay host-only on any other host (EB names, instance
IPs, localhost), where a parent-domain cookie would be rejected.

Until December 2026 the same cookies were host-only under other names
(``sessionid``, ``interoves_anon``, ``interoves_anon_sig``). A Cookie header
cannot tell a host-only cookie from a domain cookie of the same name, so the
shared ones got new names and the legacy ones are migrated here: a legacy
value is adopted under the new name when the new one is missing, or when it is
the better one of the two (a signed-in session over a guest session, a guest
identity with game history over one without). The response then writes the
adopted value as a shared cookie and deletes the legacy cookie, so each
browser migrates once per host.

The Cloudflare rule skips browsers that still send a legacy cookie: they get
interoves.com once more, are migrated there, and are redirected next time
with their login and progress.

Must run outside SessionMiddleware and AnonymousIdentityMiddleware: the
request side has to rewrite ``request.COOKIES`` before they read it, the
response side has to see the cookies they write.
"""

from __future__ import annotations

import logging
import time
from importlib import import_module

from django.conf import settings
from django.http.request import split_domain_port
from django.utils.http import http_date

from games.ops.analytics.identity import (
    ANON_COOKIE_NAME,
    ANON_SIG_COOKIE_NAME,
    LEGACY_ANON_COOKIE_NAME,
    LEGACY_ANON_SIG_COOKIE_NAME,
    bind_anonymous_identity,
    should_skip_anonymous_identity,
    signature_is_valid,
    unsigned_legacy_key_has_history,
    write_anonymous_identity_cookies,
)

logger = logging.getLogger(__name__)

LEGACY_SESSION_COOKIE_NAME = 'sessionid'
_AUTH_USER_KEY = '_auth_user_id'


def shared_cookie_domain(request) -> str | None:
    """The parent domain to scope shared cookies to on this request, if any."""
    domain = (getattr(settings, 'SHARED_COOKIE_DOMAIN', '') or '').strip().lower()
    if not domain:
        return None
    try:
        host = request.get_host()
    except Exception:
        return None
    host = split_domain_port(host)[0]
    if host == domain or host.endswith('.' + domain):
        return domain
    return None


def shared_cookie_names() -> tuple[str, ...]:
    return (settings.SESSION_COOKIE_NAME, ANON_COOKIE_NAME, ANON_SIG_COOKIE_NAME)


def _session_user_id(session_key: str):
    try:
        store = import_module(settings.SESSION_ENGINE).SessionStore(session_key=session_key)
        return store.get(_AUTH_USER_KEY)
    except Exception:
        logger.exception('shared cookies: session lookup failed')
        return None


def _key_has_history(key: str) -> bool:
    try:
        return unsigned_legacy_key_has_history(key)
    except Exception:
        logger.exception('shared cookies: anonymous history lookup failed')
        return False


def _prefer_legacy_session(current: str, legacy: str) -> bool:
    return not _session_user_id(current) and bool(_session_user_id(legacy))


def _prefer_legacy_anon(current: str, legacy: str, legacy_sig: str) -> bool:
    if not signature_is_valid(legacy, legacy_sig):
        return False
    return not _key_has_history(current) and _key_has_history(legacy)


class _Migration:
    def __init__(self):
        self.legacy_names: list[str] = []
        self.session = False
        self.anon = False


def adopt_legacy_cookies(request) -> _Migration:
    """Rewrite ``request.COOKIES`` so the new names carry the values to use."""
    migration = _Migration()
    cookies = request.COOKIES

    legacy = cookies.get(LEGACY_SESSION_COOKIE_NAME)
    if legacy is not None:
        migration.legacy_names.append(LEGACY_SESSION_COOKIE_NAME)
        current = cookies.get(settings.SESSION_COOKIE_NAME)
        if legacy and legacy != current and (not current or _prefer_legacy_session(current, legacy)):
            cookies[settings.SESSION_COOKIE_NAME] = legacy
            migration.session = True

    legacy_key = cookies.get(LEGACY_ANON_COOKIE_NAME)
    legacy_sig = cookies.get(LEGACY_ANON_SIG_COOKIE_NAME)
    for name, value in ((LEGACY_ANON_COOKIE_NAME, legacy_key), (LEGACY_ANON_SIG_COOKIE_NAME, legacy_sig)):
        if value is not None:
            migration.legacy_names.append(name)
    if legacy_key:
        current = cookies.get(ANON_COOKIE_NAME)
        if legacy_key != current and (not current or _prefer_legacy_anon(current, legacy_key, legacy_sig or '')):
            cookies[ANON_COOKIE_NAME] = legacy_key
            if legacy_sig:
                cookies[ANON_SIG_COOKIE_NAME] = legacy_sig
            else:
                cookies.pop(ANON_SIG_COOKIE_NAME, None)
            migration.anon = True
    return migration


def _write_session_cookie(request, response) -> None:
    session = getattr(request, 'session', None)
    if session is None:
        return
    # Loading drops a key whose session is gone (expired, deleted).
    session.get(_AUTH_USER_KEY)
    key = session.session_key
    if not key:
        return
    if session.get_expire_at_browser_close():
        max_age = expires = None
    else:
        max_age = session.get_expiry_age()
        expires = http_date(time.time() + max_age)
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        key,
        max_age=max_age,
        expires=expires,
        path=settings.SESSION_COOKIE_PATH,
        secure=settings.SESSION_COOKIE_SECURE or None,
        httponly=settings.SESSION_COOKIE_HTTPONLY or None,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )


def finish_migration(request, response, migration: _Migration) -> None:
    if migration.session and settings.SESSION_COOKIE_NAME not in response.cookies:
        _write_session_cookie(request, response)
    if migration.anon and ANON_COOKIE_NAME not in response.cookies:
        identity = bind_anonymous_identity(request)
        if identity is not None:
            write_anonymous_identity_cookies(response, identity)
    for name in migration.legacy_names:
        if name not in response.cookies:
            response.delete_cookie(name, path='/')
    if migration.legacy_names:
        # One line per browser and host: shows when the legacy cookies (and
        # the Cloudflare rule's exclusions for them) can be retired.
        logger.info(
            'shared_cookie_migration legacy=%s adopted_session=%s adopted_anon=%s',
            ','.join(migration.legacy_names), migration.session, migration.anon,
        )


def scope_shared_cookies(request, response) -> None:
    domain = shared_cookie_domain(request)
    if domain is None:
        return
    for name in shared_cookie_names():
        morsel = response.cookies.get(name)
        if morsel is not None:
            morsel['domain'] = domain


class SharedCookieMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Same exemptions as the anonymous identity: no Set-Cookie on static
        # files, health checks or the PDFs Cloudflare caches.
        if should_skip_anonymous_identity(request):
            return self.get_response(request)
        try:
            migration = adopt_legacy_cookies(request)
        except Exception:
            logger.exception('shared cookies: legacy adoption failed')
            migration = _Migration()
        response = self.get_response(request)
        try:
            finish_migration(request, response, migration)
            scope_shared_cookies(request, response)
        except Exception:
            logger.exception('shared cookies: response update failed')
        return response


class LegacySessionCookieASGIMiddleware:
    """Websockets: accept the legacy session cookie until the page migrates it.

    Sits between channels' CookieMiddleware and SessionMiddleware. A tab
    opened before the rename reconnects with only ``sessionid``; the next
    HTTP response it gets migrates the cookie for good.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        cookies = scope.get('cookies')
        if cookies and settings.SESSION_COOKIE_NAME not in cookies and cookies.get(LEGACY_SESSION_COOKIE_NAME):
            scope = dict(scope, cookies={**cookies, settings.SESSION_COOKIE_NAME: cookies[LEGACY_SESSION_COOKIE_NAME]})
        return await self.inner(scope, receive, send)
