"""Страница каталога Бездны (/abyss/)."""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from games.abyss.catalog import SORT_BEST, SORT_NEW, catalog
from games.abyss.service import abyss_public, abyss_visible_to
from games.daily.fresh import request_actor

logger = logging.getLogger('application')

SORT_LABELS = ((SORT_BEST, 'Лучшие'), (SORT_NEW, 'Новые'))


def _query(kind, sort, show_solved, sunk=False) -> str:
    params = {}
    if sunk:
        params['sunk'] = '1'
    if kind:
        params['kind'] = kind
    if sort != SORT_BEST:
        params['sort'] = sort
    if show_solved:
        params['solved'] = '1'
    return '?' + urlencode(params) if params else '?'


def _paywall_lead(days: int) -> str:
    if not days:
        return ''
    from games.site.http.tags.filters import ru_plural

    return (
        'Задания за последние {} {} открыты всем, а глубже — участникам клуба. '
        'Прямые ссылки на задания работают всегда, так что авторы ничего не теряют.'
    ).format(days, ru_plural(days, 'день,дня,дней'))


def abyss_page(request):
    if not abyss_visible_to(request.user):
        raise Http404()
    show_solved = request.GET.get('solved') == '1'
    sunk = request.GET.get('sunk') == '1'
    data = catalog(
        kind=(request.GET.get('kind') or '').strip() or None,
        sort=(request.GET.get('sort') or '').strip() or SORT_BEST,
        hide_solved=not show_solved,
        sunk=sunk,
        **request_actor(request),
    )
    kind, sort = data['kind'], data['sort']
    for chip in data['chips']:
        chip['url'] = _query(chip['key'], sort, show_solved, sunk)
    return render(request, 'site/abyss.html', {
        **data,
        'all_url': _query(None, sort, show_solved, sunk),
        'sorts': [
            {'key': key, 'label': label, 'url': _query(kind, key, show_solved, sunk), 'active': key == sort}
            for key, label in SORT_LABELS
        ],
        'show_solved': show_solved,
        'toggle_solved_url': _query(kind, sort, not show_solved, sunk),
        'toggle_sunk_url': _query(None, sort, show_solved, not sunk),
        'abyss_preview': not abyss_public(),
        'abyss_paywall_lead': _paywall_lead(data['free_days']),
        'abyss_paywall_benefit': 'Вся Бездна, а не только свежие задания' if data['deep_count'] else '',
        'page_title': 'Бездна',
        'show_sections_nav': True,
    })


# ---- автор: кнопки на страницах «Мои Лесенки» / «Мои Салатики» -------------

def _author_actions():
    from games.abyss.service import accept_invitation, request_publication, withdraw

    return {'publish': request_publication, 'accept': accept_invitation, 'withdraw': withdraw}


def offer_row(kind_key: str, offer) -> dict:
    """Строка предложения для страницы автора вместе с состоянием в Бездне."""
    from games.abyss.kinds import get_kind
    from games.abyss.service import attach_states

    row = get_kind(kind_key).serialize(offer)
    return attach_states(kind_key, [row])[0]


def send_choice(request):
    """Галочка «если не возьмут — в Бездну» из тела запроса отправки; None — её не было."""
    from games.site.http.request_util import parse_json_object_body

    if not abyss_visible_to(request.user) or not request.body:
        return None
    body = parse_json_object_body(request)
    if not isinstance(body, dict) or 'abyss_fallback' not in body:
        return None
    return body.get('abyss_fallback') is True


def apply_send_choice(request, kind_key: str, offer) -> None:
    from games.abyss.service import AbyssError, set_fallback

    choice = send_choice(request)
    if choice is None:
        return
    try:
        set_fallback(kind_key, offer, choice)
    except AbyssError:
        # Отправка в ежедневные уже прошла: галочка не должна её отменять.
        logger.exception('abyss fallback failed: %s:%s', kind_key, offer.pk)


@login_required
@require_POST
def author_action(request, kind, offer_id, action):
    from games.abyss.kinds import get_kind
    from games.abyss.service import AbyssError

    abyss_kind = get_kind(kind)
    handler = _author_actions().get(action)
    if abyss_kind is None or handler is None or not abyss_visible_to(request.user):
        raise Http404()
    offer = abyss_kind.model.objects.filter(pk=offer_id, user=request.user).first()
    if offer is None:
        return JsonResponse({'ok': False, 'error': 'Не найдено'}, status=404)
    try:
        handler(kind, offer, request.user)
    except AbyssError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    from games.abyss.service import quota_text

    offer.refresh_from_db()
    return JsonResponse({'ok': True, 'offer': offer_row(kind, offer), 'quota_text': quota_text(kind, request.user)})
