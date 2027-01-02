"""«Создать свой порошок» (/create_poroshki/) и страница черновика по ссылке."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from games.abyss.editing import live_edit_allowed, was_played
from games.abyss.service import abyss_visible_to, attach_states
from games.abyss.views import apply_send_choice, edited_offer_row, offer_row
from games.club.link import offer_profile_error
from games.club.offers.duplicates import poroshok_author_note
from games.club.offers.poroshki import (
    LINES_MAX,
    PoroshokOfferError,
    check_draft_answer,
    content_ready,
    create_offer,
    draft_client_spec,
    draft_hints,
    get_offer_by_share_hash,
    list_user_offers,
    preview,
    send_offer,
    serialize_offer,
    update_offer_content,
)
from games.club.offers.profiles import profile_ready_for_offers, update_offer_profile_names
from games.daily.catalog.poroshki import POEM_LINES, POROSHKI_GAME_ID, answer_parts, gap_syllables, split_lines
from games.identity import has_profile
from games.models import PoroshokOffer
from games.sections.paths import section_hub_path
from games.site.http.request_util import parse_json_object_body

_FIELDS = ('lines', 'answer', 'answers', 'syllable_check', 'comment')
_PREVIEW_FIELDS = ('lines', 'answer', 'answers', 'syllable_check')


def _context(profile, *, ready, offers, error=None):
    abyss_enabled = abyss_visible_to(profile.user)
    offers_json = [offer.to_dict() for offer in offers]
    if abyss_enabled:
        attach_states('poroshki', offers_json)
    return {
        'abyss_enabled': abyss_enabled,
        'page_title': 'Создать свой порошок',
        'profile_ready': ready,
        'profile': profile,
        'offers_json': offers_json,
        'profile_error': error,
        'show_sections_nav': True,
        'back_url': section_hub_path(POROSHKI_GAME_ID),
        'back_label': 'Все порошки',
    }


def _own_offer(request, offer_id):
    return (
        PoroshokOffer.objects.select_related('user__profile', 'accepted_link', 'reviewed_by__profile')
        .filter(pk=offer_id, user=request.user)
        .first()
    )


def _error(message, status=400):
    return JsonResponse({'ok': False, 'error': str(message)}, status=status)


@login_required
@require_http_methods(['GET', 'POST'])
def offer_poroshok_page(request):
    if not has_profile(request.user):
        return redirect('/accounts/login/?next=/create_poroshki/')
    profile = request.user.profile
    ready, _missing = profile_ready_for_offers(profile)
    if request.method == 'POST' and request.POST.get('action') == 'save_profile':
        ready, missing = update_offer_profile_names(
            profile, request.POST.get('first_name'), request.POST.get('last_name'),
        )
        if ready:
            return redirect('ui_create_poroshki')
        return render(request, 'site/create_poroshki.html', _context(
            profile, ready=False, offers=[], error=offer_profile_error(missing),
        ))
    offers = list_user_offers(request.user) if ready else []
    return render(request, 'site/create_poroshki.html', _context(profile, ready=ready, offers=offers))


@login_required
@require_POST
def offer_poroshok_create(request):
    if not has_profile(request.user):
        return _error('Нужен профиль', status=403)
    try:
        offer = create_offer(request.user)
    except PoroshokOfferError as exc:
        return _error(exc)
    return JsonResponse({'ok': True, 'offer': serialize_offer(offer).to_dict()})


@login_required
@require_http_methods(['GET', 'POST'])
def offer_poroshok_detail(request, offer_id):
    offer = _own_offer(request, offer_id)
    if offer is None:
        return _error('Не найдено', status=404)
    if request.method == 'GET':
        # Notification links point here; the list page opens the offer.
        return redirect(reverse('ui_create_poroshki') + '#offer-{}'.format(offer.pk))
    body = parse_json_object_body(request)
    if body is None:
        return _error('Некорректный JSON')
    live = live_edit_allowed('poroshki', offer)
    try:
        offer = update_offer_content(
            offer, **{key: str(body.get(key) or '') for key in _FIELDS},
            allow_non_draft=live, played=was_played('poroshki', offer),
        )
    except PoroshokOfferError as exc:
        return _error(exc)
    return JsonResponse({'ok': True, 'offer': edited_offer_row('poroshki', offer, live=live)})


@login_required
@require_POST
def offer_poroshok_send(request, offer_id):
    offer = _own_offer(request, offer_id)
    if offer is None:
        return _error('Не найдено', status=404)
    try:
        offer = send_offer(offer)
    except PoroshokOfferError as exc:
        return _error(exc)
    apply_send_choice(request, 'poroshki', offer)
    return JsonResponse({'ok': True, 'offer': offer_row('poroshki', offer)})


@login_required
@require_POST
def offer_poroshok_preview(request):
    body = parse_json_object_body(request)
    if body is None:
        return _error('Некорректный JSON')
    data = preview(**{key: str(body.get(key) or '') for key in _PREVIEW_FIELDS})
    # The draft being edited is not a duplicate of itself.
    offer_id = body.get('offer_id')
    offer = _own_offer(request, offer_id) if isinstance(offer_id, int) else None
    note = poroshok_author_note(split_lines(str(body.get('lines') or '')[:LINES_MAX]), request.user, offer)
    return JsonResponse({'ok': True, **data, 'duplicate': note.to_dict() if note else None})


def draft_offer_for_segment(segment: str):
    """Ещё не принятый порошок по ссылке; принятый открывается как день расписания."""
    offer = get_offer_by_share_hash(segment)
    if offer is None or offer.accepted_link_id:
        return None
    return offer


def draft_offer_page(request, offer):
    """Черновик: стих и проверка без попыток. В HTML только солёный хеш ответа."""
    is_author = request.user.is_authenticated and request.user.pk == offer.user_id
    ready = content_ready(offer)
    lines, parts = offer.poem_lines, answer_parts(offer.answer)
    gap = None
    if ready and parts.split and len(lines) == POEM_LINES:
        # The hidden end itself stays on the server, as the answer does.
        gap = {'line': lines.pop(), 'glued': parts.glued, 'syllables': gap_syllables(offer.answer)}
    return render(request, 'site/poroshok_offer_play.html', {
        'poem_lines': lines,
        'gap': gap,
        'syllable_check': offer.syllable_check,
        'page_title': 'Порошок',
        'offer': offer,
        'is_author': is_author,
        'ready': ready,
        'hints': draft_hints(offer) if ready else [],
        # Salted hashes only, as on a day's card: the answer itself stays out.
        'client_spec': draft_client_spec(offer) if ready else None,
        'author_name': serialize_offer(offer).user_name,
        'show_sections_nav': True,
        'back_url': section_hub_path(POROSHKI_GAME_ID),
        'back_label': 'Все порошки',
        'check_url': reverse('ui_poroshok_offer_check', args=[offer.share_hash]),
    })


@require_POST
def offer_poroshok_check(request, share_hash):
    offer = draft_offer_for_segment(share_hash)
    if offer is None or not offer.answer:
        raise Http404()
    if offer.status == PoroshokOffer.STATUS_ABYSS:
        # В Бездне порошок решают как день, с попытками: «Сдаться» здесь
        # выдавало бы ответ мимо них.
        raise Http404()
    # ``ok`` is whether the answer is right; the draft page reads only that.
    return JsonResponse(check_draft_answer(
        offer, request.POST.get('text') or '', give_up=request.POST.get('give_up') == '1',
    ))
