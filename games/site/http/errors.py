"""Site error handlers wired as ``handler404`` in the root URLconf."""

import logging

from django.http import HttpResponseNotFound
from django.template import loader

logger = logging.getLogger('application')
_overloaded_page_body: bytes | None = None


def page_not_found(request, exception=None):
    """Render 404.html without the request, so no context processor runs.

    Django's default handler renders with the request. When a context
    processor then raises (section-nav queries, analytics goals, ...), Django
    swallows the exception without a traceback and answers 500 instead: from
    Nov 21, 2026, bot probes such as /sitemap_index.xml/ sometimes raised
    «Критическая ошибка сайта» alerts this way. The template needs only
    {% static %}.
    """
    return HttpResponseNotFound(loader.render_to_string('404.html'))


def asgi_headers(scope) -> dict[str, str]:
    """First value of each ASGI header, with lowercase names."""
    parsed: dict[str, str] = {}
    for raw_name, raw_value in scope.get('headers') or ():
        name = raw_name.decode('latin1').lower()
        if name in parsed:
            continue
        parsed[name] = raw_value.decode('latin1')
    return parsed


def prefers_html_error_page(headers: dict[str, str]) -> bool:
    """Browser document navigations get the HTML page; API clients keep JSON.

    Fetch calls that set ``Accept: application/json`` or ``X-Requested-With``
    parse ``temporarily_unavailable``. A normal page load sends
    ``Sec-Fetch-Dest: document`` or ``Accept: text/html``.
    """
    lowered = {key.lower(): value for key, value in headers.items()}
    if lowered.get('x-requested-with', '').lower() == 'xmlhttprequest':
        return False
    if lowered.get('sec-fetch-dest', '').lower() == 'document':
        return True
    accept = lowered.get('accept', '').lower()
    return 'text/html' in accept and 'application/json' not in accept


def something_went_wrong_html(*, overloaded: bool = False) -> str:
    """Static «Что-то пошло не так» page. No request, so no context processors."""
    return loader.render_to_string('500.html', {'overloaded': overloaded})


def overloaded_error_page_body() -> bytes | None:
    """Cached UTF-8 page for the admission gate. None if the template fails."""
    global _overloaded_page_body
    if _overloaded_page_body is not None:
        return _overloaded_page_body
    try:
        body = something_went_wrong_html(overloaded=True).encode('utf-8')
    except Exception:
        logger.exception('failed to render the overloaded error page')
        return None
    _overloaded_page_body = body
    return body
