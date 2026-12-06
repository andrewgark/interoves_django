"""The visitor's interface language: ``?lang=en`` / ``?lang=ru`` and a cookie.

A link with ``?lang=en`` sets the cookie and redirects to the same address
without the parameter, so a shared English link opens in English and the
choice follows the visitor to every page. The cookie is scoped to the shared
parent domain, so interoves.com and ru.interoves.com agree.

While a request runs, the choice is exposed through
``games.site.ui_copy.ui_lang_for_game``: it takes effect only on pages that
have an English version (the New Year Hunt); without a choice every page is
Russian. The browser's Accept-Language is deliberately ignored.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpResponseRedirect
from django.utils.cache import patch_vary_headers

from games.site.http.middleware.shared_cookies import shared_cookie_domain
from games.site.ui_copy import (
    LANG_RU,
    UI_LANG_COOKIE,
    UI_LANG_PARAM,
    UI_LANGUAGES,
    reset_ui_language_preference,
    reset_ui_page_lang,
    set_ui_language_preference,
    set_ui_page_lang,
    ui_lang_for_game,
)

COOKIE_MAX_AGE = 365 * 24 * 60 * 60
_FORM_CONTENT_TYPES = ('application/x-www-form-urlencoded', 'multipart/form-data')


def _clean_url(request) -> str:
    params = request.GET.copy()
    params.pop(UI_LANG_PARAM, None)
    query = params.urlencode()
    return request.path + ('?' + query if query else '')


def _set_cookie(request, response, value: str) -> None:
    response.set_cookie(
        UI_LANG_COOKIE,
        value,
        max_age=COOKIE_MAX_AGE,
        path='/',
        domain=shared_cookie_domain(request),
        secure=bool(getattr(settings, 'SESSION_COOKIE_SECURE', False)),
        samesite='Lax',
    )


class UiLanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        chosen = request.GET.get(UI_LANG_PARAM)
        chosen = chosen if chosen in UI_LANGUAGES else None
        remembered = request.COOKIES.get(UI_LANG_COOKIE)
        remembered = remembered if remembered in UI_LANGUAGES else None

        if chosen and request.method in ('GET', 'HEAD'):
            response = HttpResponseRedirect(_clean_url(request))
            response['Cache-Control'] = 'private, no-store'
            _set_cookie(request, response, chosen)
            return response

        preference = remembered
        request.ui_language_preference = preference
        token = set_ui_language_preference(preference)
        page_token = set_ui_page_lang(LANG_RU)
        try:
            response = self.get_response(request)
        finally:
            reset_ui_page_lang(page_token)
            reset_ui_language_preference(token)
        if preference:
            patch_vary_headers(response, ('Cookie',))
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        game_id = _request_game_id(request, view_kwargs)
        request.ui_game_id = game_id
        set_ui_page_lang(ui_lang_for_game(game_id))
        return None


def _request_game_id(request, view_kwargs):
    """The game a request belongs to: the URL's, else the ``game_id`` the page's scripts send.

    An answer, a hint or the answer modal is fetched from a URL without the
    game in it; its HTML must come in the language of the page that asked.
    """
    game_id = view_kwargs.get('game_id')
    if game_id:
        return game_id
    game_id = request.GET.get('game_id')
    # A form post only: CsrfViewMiddleware parses those anyway, and a JSON body stays unread.
    if not game_id and request.method == 'POST' and request.content_type in _FORM_CONTENT_TYPES:
        game_id = request.POST.get('game_id')
    return game_id or None
