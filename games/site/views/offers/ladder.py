"""Публичная страница создания лесенок (/create_ladder/)."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from games.abyss.editing import live_edit_allowed, was_published
from games.abyss.service import abyss_visible_to, attach_states
from games.abyss.views import apply_send_choice, edited_offer_row, offer_row
from games.club.link import offer_profile_error
from games.club.offers.ladder import (
    LadderOfferError,
    create_offer,
    list_user_authored_ladders,
    list_user_offers,
    profile_display_name,
    profile_ready_for_offers,
    reset_raddle_progress,
    send_offer,
    serialize_offer,
    update_offer_content,
)
from games.club.offers.profiles import update_offer_profile_names
from games.identity import has_profile
from games.models import LadderOffer
from games.site.http.request_util import json_boolean_field, parse_json_object_body
from games.site.views.offers.reset import offer_reset_actors


def _offer_for_user(request, offer_id):
    return (
        LadderOffer.objects.select_related('task_group', 'accepted_link')
        .filter(pk=offer_id, user=request.user)
        .first()
    )


def _profile_context(profile, *, ready, missing, offers, authored=(), profile_error=None):
    abyss_enabled = abyss_visible_to(profile.user)
    offers_json = [offer.to_dict() for offer in offers]
    if abyss_enabled:
        attach_states('ladder', offers_json)
    return {
        'abyss_enabled': abyss_enabled,
        'page_title': 'Создать свою Лесенку',
        'profile_ready': ready,
        'profile_missing': missing,
        'profile': profile,
        'offers': offers,
        # Ladders the player wrote without an offer follow their own offers.
        'offers_json': offers_json + list(authored),
        'show_sections_nav': True,
        'profile_error': profile_error,
    }


@login_required
@require_http_methods(['GET', 'POST'])
def offer_ladder_page(request):
    if not has_profile(request.user):
        return redirect('/accounts/login/?next=/create_ladder/')
    profile = request.user.profile
    ready, missing = profile_ready_for_offers(profile)

    if request.method == 'POST' and request.POST.get('action') == 'save_profile':
        ready_after, missing_after = update_offer_profile_names(
            profile, request.POST.get('first_name'), request.POST.get('last_name'),
        )
        if not ready_after:
            return render(request, 'ui/offer_ladder.html', _profile_context(
                profile,
                ready=False,
                missing=missing_after,
                offers=[],
                profile_error=offer_profile_error(missing_after),
            ))
        return redirect('new_create_ladder')

    offers = list_user_offers(request.user) if ready else []
    authored = list_user_authored_ladders(request.user) if ready else []
    return render(request, 'ui/offer_ladder.html', _profile_context(
        profile, ready=ready, missing=missing, offers=offers, authored=authored,
    ))


@login_required
@require_POST
def offer_ladder_create(request):
    if not has_profile(request.user):
        return JsonResponse({'ok': False, 'error': 'Нужен профиль'}, status=403)
    try:
        offer = create_offer(request.user)
        row = serialize_offer(offer)
    except LadderOfferError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'offer': row.to_dict()})


@login_required
@require_http_methods(['GET', 'POST'])
def offer_ladder_detail(request, offer_id):
    offer = _offer_for_user(request, offer_id)
    if offer is None:
        return JsonResponse({'ok': False, 'error': 'Не найдено'}, status=404)
    if request.method == 'GET':
        # Old notification links point here; send browsers to the list page.
        return redirect(reverse('new_create_ladder') + '#offer-{}'.format(offer.pk))
    body = parse_json_object_body(request)
    if body is None:
        return JsonResponse({'ok': False, 'error': 'Некорректный JSON'}, status=400)
    words = body.get('words')
    hints = body.get('hints')
    if not isinstance(words, list) or not isinstance(hints, list):
        return JsonResponse({'ok': False, 'error': 'Нужны words и hints'}, status=400)
    emojis = body.get('emojis')
    if emojis is not None and not isinstance(emojis, list):
        return JsonResponse({'ok': False, 'error': 'emojis должен быть списком'}, status=400)
    try:
        mixed_script = json_boolean_field(body, 'mixed_script')
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    live = live_edit_allowed('ladder', offer)
    try:
        offer = update_offer_content(
            offer,
            words=words,
            hints=hints,
            emojis=emojis,
            intro=str(body.get('intro') or ''),
            title=str(body.get('title') or '') if 'title' in body else None,
            author=str(body.get('author') or profile_display_name(request.user.profile)),
            comment=str(body.get('comment') or ''),
            mixed_script=mixed_script,
            allow_non_draft=live,
            reset_actor_user=request.user,
            played=was_published('ladder', offer),
        )
    except LadderOfferError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'offer': edited_offer_row('ladder', offer, live=live)})


@login_required
@require_POST
def offer_ladder_send(request, offer_id):
    offer = _offer_for_user(request, offer_id)
    if offer is None:
        return JsonResponse({'ok': False, 'error': 'Не найдено'}, status=404)
    try:
        offer = send_offer(offer)
    except LadderOfferError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    apply_send_choice(request, 'ladder', offer)
    return JsonResponse({'ok': True, 'offer': offer_row('ladder', offer)})


@require_POST
def offer_ladder_reset(request, offer_id):
    """Сброс собственного решения на пользовательской Лесенке."""
    offer = (
        LadderOffer.objects.select_related('task_group')
        .filter(pk=offer_id)
        .first()
    )
    if offer is None:
        return JsonResponse({'ok': False, 'error': 'Не найдено'}, status=404)
    reset_actors = offer_reset_actors(request, offer)
    if reset_actors is None:
        return JsonResponse({'ok': False, 'error': 'Нет доступа'}, status=403)
    task = offer.task_group.tasks.filter(number='1').first()
    if task is None:
        return JsonResponse({'ok': False, 'error': 'Задание не найдено'}, status=404)
    try:
        n = sum(
            reset_raddle_progress(task=task, **actor)
            for actor in reset_actors
        )
    except LadderOfferError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'deleted_attempts': n})
