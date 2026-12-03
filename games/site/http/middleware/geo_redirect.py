"""Send visitors outside Russia from ru.interoves.com to interoves.com.

ru.interoves.com exists for Russia, where Cloudflare is throttled; its path
(UltraVDS → Tailscale relay → AWS) is slower and stalls for a minute or two a
few times a day. Everyone else is better served by interoves.com directly.
The opposite direction is a Cloudflare Redirect Rule (infra/ru-proxy/README.md).

Only page navigations are redirected (never fetch/XHR, POST, websockets), and
only when site_version.suggested_version() would suggest interoves.com: the
country is known and not RU, there is no saved choice in the site-version
menu, and the route and query carry nothing host-bound (OAuth, payments,
one-time links).

Cloudflare (CF-IPCountry) and our GeoIP database can disagree about an
address; the two redirects would then bounce the visitor back and forth. The
first redirect sets a short-lived cookie for the parent domain, and while it is
present this middleware does not redirect again, so such a visitor stays on
ru.interoves.com after at most one round trip a day.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.http import HttpResponseRedirect

from games.ops.analytics.identity import should_skip_anonymous_identity
from games.site.http import site_version
from games.site.http.visitor_country import visitor_country

logger = logging.getLogger(__name__)

BOUNCE_COOKIE_NAME = 'interoves_geo_redirected'
BOUNCE_COOKIE_MAX_AGE = 24 * 60 * 60


def _is_page_navigation(request) -> bool:
    mode = request.headers.get('Sec-Fetch-Mode')
    if mode is not None:
        return mode == 'navigate' and request.headers.get('Sec-Fetch-Dest', 'document') == 'document'
    # Browsers without Fetch Metadata, and crawlers.
    return 'text/html' in request.headers.get('Accept', '')


def intl_redirect_url(request) -> str | None:
    """interoves.com URL for this ru.interoves.com request, or None to serve it here."""
    if site_version.current_version(request) != site_version.RU:
        return None
    if request.method != 'GET' or should_skip_anonymous_identity(request):
        return None
    if BOUNCE_COOKIE_NAME in request.COOKIES or not _is_page_navigation(request):
        return None
    if site_version.suggested_version(request) != site_version.INTL:
        return None
    return site_version.alternate_url(request, site_version.INTL)


class GeoRedirectMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            target = intl_redirect_url(request)
        except Exception:
            logger.exception('geo redirect: decision failed')
            target = None
        if target is None:
            return self.get_response(request)
        response = HttpResponseRedirect(target)
        response['Cache-Control'] = 'private, no-store'
        response.set_cookie(
            BOUNCE_COOKIE_NAME,
            '1',
            max_age=BOUNCE_COOKIE_MAX_AGE,
            domain=getattr(settings, 'SHARED_COOKIE_DOMAIN', '') or None,
            path='/',
            secure=settings.SESSION_COOKIE_SECURE or None,
            httponly=True,
            samesite='Lax',
        )
        logger.info('geo_redirect_to_intl country=%s path=%s', visitor_country(request), request.path)
        return response
