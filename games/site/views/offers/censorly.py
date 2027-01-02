"""Player page for creating Wikipedia Censorly games and suggesting them daily."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from games.abyss.service import abyss_visible_to, attach_states, quota_text
from games.abyss.views import apply_send_choice, offer_row
from games.club.link import offer_profile_error
from games.club.offers.censorly import CensorlyOfferError, create_offer, list_user_offers, send_offer
from games.club.offers.duplicates import NOTHING_FOUND, author_note, find_duplicates
from games.club.offers.profiles import profile_ready_for_offers, update_offer_profile_names
from games.daily.catalog.censorly import CENSORLY_GAME_ID
from games.identity import has_profile
from games.models import CensorlyOffer
from games.puzzles.censorly.article.wiki import WikiFetchError, article_redirect_titles, suggest_article_titles
from games.puzzles.censorly.random_game import create_from_title
from games.sections.paths import section_hub_path
from games.site.http.request_util import parse_json_object_body
from games.site.views.offers.rate_limit import rate_limit_response

SUGGEST_LIMIT = 60
SUGGEST_WINDOW_SECONDS = 60
CREATE_LIMIT = 30
CREATE_WINDOW_SECONDS = 60 * 60


def _page_context(profile, *, ready, missing, offers, error=None):
    abyss_enabled = abyss_visible_to(profile.user)
    offers_json = [offer.to_dict() for offer in offers]
    if abyss_enabled:
        attach_states('censorly', offers_json)
    return {
        'abyss_enabled': abyss_enabled,
        'abyss_quota_text': quota_text('censorly', profile.user) if abyss_enabled else '',
        'page_title': 'Создать Цензурку',
        'profile_ready': ready,
        'profile_missing': missing,
        'profile': profile,
        'offers_json': offers_json,
        'profile_error': error,
        'show_sections_nav': True,
        'back_url': section_hub_path(CENSORLY_GAME_ID),
        'back_label': 'Все Цензурки',
    }


@login_required
@require_http_methods(['GET', 'POST'])
def offer_censorly_page(request):
    if not has_profile(request.user):
        return redirect('/accounts/login/?next=/create_censorly/')
    profile = request.user.profile
    ready, missing = profile_ready_for_offers(profile)
    if request.method == 'POST' and request.POST.get('action') == 'save_profile':
        ready, missing = update_offer_profile_names(
            profile, request.POST.get('first_name'), request.POST.get('last_name'),
        )
        if ready:
            return redirect('ui_create_censorly')
        return render(request, 'site/create_censorly.html', _page_context(
            profile, ready=False, missing=missing, offers=[], error=offer_profile_error(missing),
        ))
    offers = list_user_offers(request.user) if ready else []
    return render(request, 'site/create_censorly.html', _page_context(
        profile, ready=ready, missing=missing, offers=offers,
    ))


@login_required
@require_GET
def offer_censorly_suggest(request):
    query = (request.GET.get('q') or '').strip()
    if len(query) < 2:
        return JsonResponse({'ok': True, 'titles': []})
    limited = rate_limit_response(
        CENSORLY_GAME_ID, request.user.pk, 'suggest', limit=SUGGEST_LIMIT,
        window_seconds=SUGGEST_WINDOW_SECONDS,
        message='Слишком много запросов. Подождите минуту.',
    )
    if limited is not None:
        return limited
    try:
        titles = suggest_article_titles(query)
    except WikiFetchError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=502)
    found = find_duplicates(CENSORLY_GAME_ID, titles)
    notes = {title: author_note(CENSORLY_GAME_ID, found.get(title, ()), request.user) for title in titles}
    return JsonResponse({
        'ok': True,
        'titles': titles,
        'notes': {title: note.to_dict() for title, note in notes.items() if note is not None},
        'nothing_found': NOTHING_FOUND,
    })


@login_required
@require_POST
def offer_censorly_create(request):
    if not has_profile(request.user):
        return JsonResponse({'ok': False, 'error': 'Нужен профиль'}, status=403)
    ready, _missing = profile_ready_for_offers(request.user.profile)
    if not ready:
        return JsonResponse({'ok': False, 'error': 'Заполните профиль и привяжите Telegram'}, status=403)
    body = parse_json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    title = str(body.get('title') or '').strip()
    if not title:
        return JsonResponse({'ok': False, 'error': 'Выберите статью Wikipedia'}, status=400)
    if len(title) > 255:
        return JsonResponse({'ok': False, 'error': 'Название слишком длинное'}, status=400)
    limited = rate_limit_response(
        CENSORLY_GAME_ID, request.user.pk, 'create', limit=CREATE_LIMIT,
        window_seconds=CREATE_WINDOW_SECONDS,
        message='Можно создать не больше 30 Цензурок в час. Попробуйте позже.',
    )
    if limited is not None:
        return limited
    try:
        party = create_from_title(title)
    except WikiFetchError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    try:
        offer = create_offer(
            request.user, party, comment=str(body.get('comment') or ''),
            other_titles=article_redirect_titles(party.wiki_title),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'offer': offer_row('censorly', offer)})


@login_required
@require_POST
def offer_censorly_send(request, offer_id):
    offer = CensorlyOffer.objects.filter(pk=offer_id, user=request.user).first()
    if offer is None:
        return JsonResponse({'ok': False, 'error': 'Не найдено'}, status=404)
    try:
        offer = send_offer(offer)
    except CensorlyOfferError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    apply_send_choice(request, 'censorly', offer)
    return JsonResponse({'ok': True, 'offer': offer_row('censorly', offer)})
