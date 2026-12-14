"""Страница каталога Бездны (/abyss/)."""

from __future__ import annotations

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render

from games.abyss.catalog import SORT_BEST, SORT_NEW, catalog
from games.abyss.service import abyss_public, abyss_visible_to
from games.daily.fresh import request_actor

SORT_LABELS = ((SORT_BEST, 'Лучшие'), (SORT_NEW, 'Новые'))


def _query(kind, sort, show_solved) -> str:
    params = {}
    if kind:
        params['kind'] = kind
    if sort != SORT_BEST:
        params['sort'] = sort
    if show_solved:
        params['solved'] = '1'
    return '?' + urlencode(params) if params else '?'


def abyss_page(request):
    if not abyss_visible_to(request.user):
        raise Http404()
    show_solved = request.GET.get('solved') == '1'
    data = catalog(
        kind=(request.GET.get('kind') or '').strip() or None,
        sort=(request.GET.get('sort') or '').strip() or SORT_BEST,
        hide_solved=not show_solved,
        **request_actor(request),
    )
    kind, sort = data['kind'], data['sort']
    for chip in data['chips']:
        chip['url'] = _query(chip['key'], sort, show_solved)
    return render(request, 'site/abyss.html', {
        **data,
        'all_url': _query(None, sort, show_solved),
        'sorts': [
            {'key': key, 'label': label, 'url': _query(kind, key, show_solved), 'active': key == sort}
            for key, label in SORT_LABELS
        ],
        'show_solved': show_solved,
        'toggle_solved_url': _query(kind, sort, not show_solved),
        'abyss_preview': not abyss_public(),
        'page_title': 'Бездна',
        'show_sections_nav': True,
    })
