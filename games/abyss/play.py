"""Страница задания из Бездны: плашка «Из Бездны» и «Следующее из Бездны»."""

from __future__ import annotations

from django.urls import reverse

from games.abyss.catalog import next_entry
from games.abyss.kinds import author_name, get_kind
from games.abyss.models import AbyssEntry
from games.abyss.service import abyss_visible_to, entry_for_offer
from games.community.visibility import player_urls_for_users


def play_context(request, kind_key: str, offer, *, anon_key=None) -> dict | None:
    """Контекст для опубликованного в Бездне задания, иначе None.

    Пока Бездна скрыта, плашку видят только те, кому виден каталог: иначе
    ссылка «Из Бездны» вела бы на 404.
    """
    kind = get_kind(kind_key)
    if kind is None or offer is None or not abyss_visible_to(request.user):
        return None
    entry = entry_for_offer(kind_key, offer.pk)
    if entry is None or not entry.is_published:
        return None
    return _context(request, kind, entry, offer, anon_key=anon_key)


def play_context_for_task_group(request, task_group_id, *, anon_key=None) -> dict | None:
    """То же по заданию: у Цензурки страница знает партию, а не предложение."""
    if not task_group_id or not abyss_visible_to(request.user):
        return None
    entry = AbyssEntry.objects.filter(task_group_id=task_group_id, status=AbyssEntry.STATUS_PUBLISHED).first()
    kind = get_kind(entry.kind) if entry is not None else None
    if kind is None:
        return None
    offer = kind.model.objects.select_related('user', 'user__profile').filter(pk=entry.offer_id).first()
    if offer is None:
        return None
    return _context(request, kind, entry, offer, anon_key=anon_key)


def _context(request, kind, entry, offer, *, anon_key=None) -> dict:
    user = request.user if request.user.is_authenticated else None
    following = next_entry(entry.pk, user=user, anon_key=None if user else anon_key)
    return {
        'entry_id': entry.pk,
        'kind': kind.key,
        'kind_label': kind.label,
        'ph_icon': kind.ph_icon,
        'author': author_name(offer),
        'author_url': player_urls_for_users([offer.user_id], viewer=user).get(offer.user_id, ''),
        'is_author': user is not None and offer.user_id == user.pk,
        'catalog_url': reverse('ui_abyss'),
        'next_url': following.play_url if following is not None else '',
        'next_title': following.title if following is not None else '',
        'next_kind_label': following.kind_label if following is not None else '',
        'next_label': following.label if following is not None else '',
        'label': entry.label,
    }
