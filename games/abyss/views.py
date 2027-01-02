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


def _query(kind, sort, sunk=False) -> str:
    """``sort`` — только если не порядок по умолчанию."""
    params = {}
    if sunk:
        params['sunk'] = '1'
    if kind:
        params['kind'] = kind
    if sort:
        params['sort'] = sort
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
    # Раскрыт ли блок «Утонувшие»; фильтры и порядок сохраняют это состояние.
    sunk = request.GET.get('sunk') == '1'
    # Решённые скрывает кнопка с глазом в браузере (общая настройка сайта), сервер отдаёт все.
    data = catalog(
        kind=(request.GET.get('kind') or '').strip() or None,
        sort=(request.GET.get('sort') or '').strip() or None,
        **request_actor(request),
    )
    kind, sort = data['kind'], data['sort']
    sort_param = '' if sort == data['default_sort'] else sort
    create_links = _create_links()
    for chip in data['chips']:
        chip['url'] = _query(chip['key'], sort_param, sunk)
    return render(request, 'site/abyss.html', {
        **data,
        'all_url': _query(None, sort_param, sunk),
        'sorts': [
            {
                'key': key, 'label': label, 'active': key == sort,
                'url': _query(kind, '' if key == data['default_sort'] else key, sunk),
            }
            for key, label in SORT_LABELS
        ],
        'create_links': create_links,
        # Выбранный тип пуст: вместо списка — ссылка на его конструктор.
        'kind_create': next((link for link in create_links if link['key'] == kind), None),
        'sunk_open': sunk,
        'abyss_preview': not abyss_public(),
        'abyss_paywall_lead': _paywall_lead(data['free_days']),
        'abyss_paywall_benefit': 'Вся Бездна, а не только свежие задания' if data['deep_count'] else '',
        'page_title': 'Бездна',
        'show_sections_nav': True,
    })


# Конструкторы: в том же порядке, что игры на главной.
_CREATE_LINKS = {
    'ladder': ('ui_create_ladder', 'ladder', 'Лесенку'),
    'salad': ('ui_create_salad', 'bowl-food', 'Салатик'),
    'censorly': ('ui_create_censorly', 'newspaper', 'Цензурку'),
    'cryptic': ('ui_create_cryptic', 'key', 'Криптик'),
    'poroshki': ('ui_create_poroshki', 'feather', 'Порошок'),
    'alphabetty': ('ui_create_alphabetty', 'text-aa', 'Алфавитку'),
}


def _create_links() -> list[dict]:
    from django.urls import reverse

    from games.abyss.kinds import keys_in_hub_order

    return [
        {
            'key': key, 'url': reverse(_CREATE_LINKS[key][0]),
            'ph_icon': _CREATE_LINKS[key][1], 'label': _CREATE_LINKS[key][2],
        }
        for key in keys_in_hub_order() if key in _CREATE_LINKS
    ]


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


def edited_offer_row(kind_key: str, offer, *, live: bool) -> dict:
    """Ответ на сохранение со страницы автора; ``live`` — правили задание в Бездне.

    Тогда строка идёт с состоянием в Бездне, а каталог и модератор узнают о правке (live_edited).
    """
    from games.abyss.editing import live_edited
    from games.abyss.kinds import get_kind

    if not live:
        return get_kind(kind_key).serialize(offer)
    live_edited(kind_key, offer)
    return offer_row(kind_key, offer)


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


# ---- задание по номеру: /abyss/<kind>/b-N/ ----------------------------------

def _is_deep(request, entry, offer) -> bool:
    """«Глубина»: старше ``ABYSS_FREE_DAYS`` и посетитель не в клубе.

    Автору и тем, кто уже начинал задание, оно открыто, как решённый выпуск архива.
    """
    from datetime import timedelta

    from django.utils import timezone

    from games.abyss.catalog import free_days

    days = free_days()
    if not days or entry.published_at is None or entry.published_at >= timezone.now() - timedelta(days=days):
        return False
    user = request.user if request.user.is_authenticated else None
    if user is not None and user.pk == offer.user_id:
        return False
    from games.club.access.archive import has_club_access

    if has_club_access(user):
        return False
    from games.models import PlayerStartedGame

    actor = request_actor(request)
    if actor.get('user') is not None:
        started = PlayerStartedGame.objects.filter(task_group_id=entry.task_group_id, user=actor['user'])
    elif actor.get('anon_key'):
        started = PlayerStartedGame.objects.filter(task_group_id=entry.task_group_id, anon_key=actor['anon_key'])
    else:
        return True
    return not started.exists()


def _numbered_offer(request, kind, segment):
    """(kind, entry, offer) по адресу /abyss/<kind>/b-N/; entry None — нет такого номера."""
    from games.abyss.kinds import get_kind
    from games.abyss.public import SEGMENT_RE, entry_by_number

    if not abyss_visible_to(request.user):
        raise Http404()
    abyss_kind = get_kind(kind)
    match = SEGMENT_RE.match(segment or '')
    if abyss_kind is None or match is None:
        raise Http404()
    entry = entry_by_number(abyss_kind.key, int(match.group(1)))
    if entry is None:
        raise Http404()
    offer = abyss_kind.model.objects.select_related('user', 'user__profile', *abyss_kind.related).filter(
        pk=entry.offer_id,
    ).first()
    return abyss_kind, entry, offer


def _is_open(entry, offer) -> bool:
    from games.abyss.public import OPEN_STATUSES

    return offer is not None and entry.status in OPEN_STATUSES and offer.status == 'abyss'


def _route_hash(abyss_kind, offer) -> str:
    """Хэш, по которому задание открывается в своей игре (у Цензурки — хэш партии)."""
    if abyss_kind.key == 'censorly':
        return offer.party.share_hash
    return offer.share_hash


# Запросы номерной страницы: таймер, таблица и статистика у всех (games.abyss.results),
# ходы у Алфавитки и Цензурки — свои.
_ACTIONS = {
    'alphabetty': ('guess', 'state', 'prefix', 'hint', 'suggest'),
    'censorly': ('guess', 'state', 'hint'),
}


def _dispatch(request, abyss_kind, route_hash, action):
    if action == 'timing':
        from games.site.views.daily.timing import daily_solve_timing

        if abyss_kind.key == 'censorly':
            return daily_solve_timing(request, 'censorly', share_hash=route_hash)
        return daily_solve_timing(request, abyss_kind.game_id, number=route_hash)
    if action not in _ACTIONS.get(abyss_kind.key, ()):
        raise Http404()
    if abyss_kind.key == 'alphabetty':
        from games.site.views.daily import alphabetty as views

        return getattr(views, 'alphabetty_{}'.format(action))(request, route_hash)
    from games.site.views.daily import censorly as views

    return getattr(views, 'censorly_{}'.format(action))(request, share_hash=route_hash)


def numbered_action(request, kind, segment, action):
    """Ходы, состояние и таймер задания, открытого по номеру: хэш в адресах не нужен."""
    from games.abyss.public import mark_via_number

    abyss_kind, entry, offer = _numbered_offer(request, kind, segment)
    if not _is_open(entry, offer) or _is_deep(request, entry, offer):
        raise Http404()
    mark_via_number(request, entry)
    if action in ('results', 'statistics'):
        from games.abyss import results

        handler = results.results_page if action == 'results' else results.statistics
        return handler(request, abyss_kind, entry)
    return _dispatch(request, abyss_kind, _route_hash(abyss_kind, offer), action)


def numbered_page(request, kind, segment):
    """Задание из Бездны по номеру: публичный адрес вместо хэша автора."""
    from games.abyss.catalog import free_days
    from games.abyss.public import mark_via_number, title

    abyss_kind, entry, offer = _numbered_offer(request, kind, segment)
    name = title(entry)
    if not _is_open(entry, offer):
        return render(request, 'site/abyss_gone.html', {
            'page_title': name, 'abyss_title': name, 'show_sections_nav': True,
        }, status=410)
    if _is_deep(request, entry, offer):
        return render(request, 'site/abyss_locked.html', {
            'page_title': name,
            'abyss_title': name,
            'abyss_paywall_lead': _paywall_lead(free_days()),
            'show_sections_nav': True,
        })
    mark_via_number(request, entry)
    route_hash = _route_hash(abyss_kind, offer)
    if abyss_kind.key == 'alphabetty':
        from games.site.views.daily.alphabetty import alphabetty_play_page

        return alphabetty_play_page(request, route_hash)
    if abyss_kind.key == 'censorly':
        from games.site.views.daily.censorly import censorly_play_page

        return censorly_play_page(request, share_hash=route_hash)
    from games.site.pages.play.page import task_group_page

    return task_group_page(request, abyss_kind.game_id, route_hash)
