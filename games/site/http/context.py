"""Context for main UI templates (root URLs)."""

import logging
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from games.ops.analytics.events import (
    consume_pending_goals,
    pending_next_game_vote_payment_goals,
    pending_signup_goals,
    pending_subscription_goals,
    pending_ticket_purchase_goals,
)

logger = logging.getLogger('application')


def unverified_telegram_prompt(request):
    """Typed Telegram nick that still needs a real login, for the claim popup."""
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return {'unverified_telegram_handle': ''}
    from games.models import Profile
    try:
        profile = user.profile
    except Profile.DoesNotExist:
        return {'unverified_telegram_handle': ''}
    if profile.telegram_verified:
        return {'unverified_telegram_handle': ''}
    handle = str(profile.telegram_handle or '').strip().lstrip('@')
    return {'unverified_telegram_handle': handle}


def ui_notices(request):
    """Notice keys the signed-in player has seen; queried only if a template asks."""
    from django.utils.functional import SimpleLazyObject

    from games.identity.ui_notices import seen_keys
    return {'ui_notices_seen': SimpleLazyObject(lambda: seen_keys(getattr(request, 'user', None)))}


def offline_actor(request):
    """Whose offline moves this browser page queues (static/js/offline_outbox.js).

    The user when logged in, else the browser's anonymous identity; team play
    has no offline moves. A short HMAC tag, never the raw id.
    """
    from games.ops.analytics.identity import gameplay_anon_key
    from games.site.session.gameplay_context import actor_tag

    user = getattr(request, 'user', None)
    if user is not None and getattr(user, 'is_authenticated', False):
        return {'offline_actor': actor_tag(user=user)}
    try:
        anon_key = gameplay_anon_key(request)
    except Exception:
        anon_key = None
    return {'offline_actor': actor_tag(anon_key=anon_key)}


def site_deploy_version(_request):
    """Expose SITE_DEPLOY_VERSION for deploy_version_check.js (HTML vs live API)."""
    v = getattr(settings, "SITE_DEPLOY_VERSION", "") or ""
    return {"site_deploy_version": str(v).strip()}


# A Club offer goes to regulars: players who have finished games on this many
# distinct days. Nearly all paying members played 20+ of the last 30 days.
CLUB_OFFER_MIN_ACTIVE_DAYS = 7
CLUB_OFFER_COOLDOWN_DAYS = 14
SIGNUP_PROMPT_MIN_ACTIVE_DAYS = 3


def club_archive_ui(request):
    """Feature-flagged archive upsell UI and subscriber community link."""
    user = getattr(request, 'user', None)
    if not getattr(settings, 'CLUB_ARCHIVE_GATING_ENABLED', False):
        from games.club.access.archive import has_club_access
        random_access = bool(
            user
            and user.is_authenticated
            and getattr(request, 'path', '').startswith('/alphabetty')
            and has_club_access(user)
        )
        return {
            'club_archive_gating_enabled': False,
            'random_alphabetty_has_access': random_access,
        }
    from games.club.access.archive import has_club_access
    from games.ops.telegram.transport.config import club_invite_url
    if not user or not user.is_authenticated:
        return {
            'club_archive_gating_enabled': True,
            'club_archive_offer_available': False,
            'club_archive_has_access': False,
            'random_alphabetty_has_access': False,
            'club_archive_telegram_url': '',
        }
    club_access = has_club_access(user)
    profile = getattr(user, 'profile', None)
    now = timezone.now()
    offer_snoozed = (
        getattr(profile, 'club_archive_offer_never', False)
        or (
            getattr(profile, 'club_archive_offer_deferred_until', None) is not None
            and profile.club_archive_offer_deferred_until > now
        )
        or (
            getattr(profile, 'club_archive_offer_last_shown_at', None) is not None
            and profile.club_archive_offer_last_shown_at > now - timedelta(days=CLUB_OFFER_COOLDOWN_DAYS)
        )
    )
    context = {
        'club_archive_gating_enabled': True,
        'club_archive_offer_available': False,
        'club_archive_has_access': club_access,
        'random_alphabetty_has_access': club_access,
        'club_archive_telegram_url': club_invite_url() if club_access else '',
    }
    if club_access or offer_snoozed or getattr(request, 'path', '') == '/subscription/':
        return context
    from games.club.metrics import club_member_count
    from games.club.offers.archive_pitch import archive_pitch
    from games.daily.activity import active_days
    days = active_days(user=user)
    if days >= CLUB_OFFER_MIN_ACTIVE_DAYS:
        context.update({
            'club_archive_offer_available': True,
            'club_offer_active_days': days,
            'club_offer_member_count': club_member_count(),
            'club_offer_pitch': archive_pitch(user),
        })
    return context


def signup_prompt(request):
    """Whether to offer an anonymous regular to sign up and keep their progress.

    Evaluated lazily: only daily game pages include the card.
    """
    from django.utils.functional import SimpleLazyObject

    def prompt():
        user = getattr(request, 'user', None)
        if user is None or user.is_authenticated:
            return {'show': False, 'days': 0}
        from games.daily.activity import active_days
        from games.ops.analytics.identity import gameplay_anon_key
        anon_key = gameplay_anon_key(request)
        days = active_days(anon_key=anon_key) if anon_key else 0
        return {'show': days >= SIGNUP_PROMPT_MIN_ACTIVE_DAYS, 'days': days}

    return {'signup_prompt': SimpleLazyObject(prompt)}


def daily_player(request):
    """Lazy: on how many days the visitor has finished daily games.

    A newcomer (no finished game yet) is spared Club upsells that sit between
    them and their first move, such as the locked «Случайная игра» button.
    """
    from django.utils.functional import SimpleLazyObject

    def load():
        from games.daily.activity import active_days
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            days = active_days(user=user)
        else:
            from games.ops.analytics.identity import gameplay_anon_key
            anon_key = gameplay_anon_key(request)
            days = active_days(anon_key=anon_key) if anon_key else 0
        return {'days': days, 'newcomer': days == 0}

    return {'daily_player': SimpleLazyObject(load)}


def analytics_bootstrap(request):
    counter_id = getattr(settings, 'YANDEX_METRIKA_COUNTER_ID', 0) or 0
    user = getattr(request, 'user', None)
    goals = (
        consume_pending_goals(request)
        + pending_signup_goals(user)
        + pending_ticket_purchase_goals(user)
        + pending_subscription_goals(user)
        + pending_next_game_vote_payment_goals(user)
    )
    deduped = {}
    for goal in goals:
        if isinstance(goal, dict) and goal.get('goal'):
            deduped[str(goal.get('key') or goal['goal'])] = goal
    return {
        'yandex_metrika_counter_id': int(counter_id),
        'pending_analytics_goals': list(deduped.values()),
    }


def _abyss_latest_iso() -> str:
    """Последняя публикация в Бездне для точки в меню; пусто — точки нет.

    Точка того же синего цвета, что «не решено», и выключается тем же флагом.
    """
    from datetime import timezone as dt_timezone

    from games.abyss.catalog import latest_published_at

    if not settings.DAILY_FRESH_DOTS_ENABLED:
        return ''

    latest = latest_published_at()
    return latest.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%S') if latest is not None else ''


def ui_section_games(request):
    """Section menu of the header, built only where a page shows it.

    The page asks for the menu with show_sections_nav; the lists are lazy,
    so a page without the menu runs none of their queries.
    """
    from django.utils.functional import SimpleLazyObject

    from games.abyss.service import abyss_visible_to
    from games.sections.hub import daily_nav_items
    from games.sections.paths import is_root_section_game
    from games.site.views.pages.ui import get_section_games
    tz = 'Europe/Moscow'
    try:
        profile = getattr(request.user, 'profile', None)
        if profile and getattr(profile, 'timezone', None):
            tz = profile.timezone
    except Exception:
        pass

    match = getattr(request, 'resolver_match', None)
    url_name = (match.url_name or '') if match else ''
    kwargs = (match.kwargs or {}) if match else {}
    game_id = kwargs.get('game_id')
    nav_desyatochki_active = False
    if url_name in ('ui_folder', 'new_folder') and kwargs.get('slug') == 'games':
        nav_desyatochki_active = True
    elif url_name in (
        'ui_main_game', 'new_main_game',
        'ui_results', 'new_results',
        'ui_tournament_results', 'new_tournament_results',
        'ui_game_progress', 'new_game_progress',
    ):
        nav_desyatochki_active = not game_id or not is_root_section_game(game_id)
    elif url_name in ('ui_task_group', 'new_task_group') and game_id:
        nav_desyatochki_active = not is_root_section_game(game_id)

    def unfinished_daily_games():
        from games.daily.fresh import request_actor, unfinished_latest_game_ids
        try:
            return unfinished_latest_game_ids(**request_actor(request))
        except Exception:
            logger.exception('Daily nav dots failed')
            return frozenset()

    return {
        'section_games': SimpleLazyObject(lambda: get_section_games(request)),
        'daily_nav_sections': SimpleLazyObject(daily_nav_items),
        # Lazy: evaluated only where the nav shows the daily sections.
        'daily_nav_fresh': SimpleLazyObject(unfinished_daily_games),
        'user_timezone': tz,
        'nav_desyatochki_active': nav_desyatochki_active,
        # Без запросов: флаг из настроек и is_staff.
        'abyss_nav_visible': abyss_visible_to(getattr(request, 'user', None)),
        # Lazy: только где меню показывает Бездну; берётся из кеша каталога.
        'abyss_nav_latest': SimpleLazyObject(_abyss_latest_iso),
    }


def ui_language(request):
    """Interface language of the page and the link that switches it.

    Russian unless the visitor chose English and the page has an English
    version (the New Year Hunt); only such pages show the switch.
    """
    from django.utils.http import url_has_allowed_host_and_scheme

    from games.site.ui_copy import UI_LANG_PARAM, game_has_english, ui_lang_for_game

    # Set by UiLanguageMiddleware.process_view: the URL's game, or the one the page's script sent.
    game_id = getattr(request, 'ui_game_id', None)
    lang = ui_lang_for_game(game_id)

    params = request.GET.copy()
    # The links repeat the page's own query, but never an outside ?next=:
    # pages ignore one, and the header must not echo it either.
    if 'next' in params and not url_has_allowed_host_and_scheme(params.get('next'), allowed_hosts=None):
        params.pop('next')

    def url_for(code):
        query = params.copy()
        query[UI_LANG_PARAM] = code
        return request.path + '?' + query.urlencode()

    return {
        'ui_lang': lang,
        'ui_lang_switchable': game_has_english(game_id),
        'ui_lang_switch_to': 'ru' if lang == 'en' else 'en',
        'ui_lang_switch_url': url_for('ru' if lang == 'en' else 'en'),
        'ui_lang_url_ru': url_for('ru'),
        'ui_lang_url_en': url_for('en'),
    }


def _authenticated_user(request):
    user = getattr(request, 'user', None)
    if user is not None and getattr(user, 'is_authenticated', False):
        return user
    return None


def _lazy_nav_value(compute, default, event):
    """A header badge value computed only if the page renders the header.

    Every page on site/base.html shows the same header, so these values are
    offered on every request; pages without the header (admin, JSON
    fragments) never evaluate them and pay nothing.
    """
    from django.utils.functional import SimpleLazyObject

    def load():
        try:
            return compute()
        except Exception:
            logger.exception('event=%s', event)
            return default

    return SimpleLazyObject(load)


def feedback_nav(request):
    """Unread admin replies for the profile icon badge (not realtime)."""
    user = _authenticated_user(request)
    if user is None:
        return {'has_unread_feedback': False}

    def compute():
        from games.site.pages.profile.feedback import user_has_unread_feedback

        return user_has_unread_feedback(user)

    return {'has_unread_feedback': _lazy_nav_value(compute, False, 'feedback_nav_failed')}


def friends_nav(request):
    """Pending incoming friend requests for the nav badge (cached per user)."""
    user = _authenticated_user(request)
    if user is None:
        return {'friend_requests_count': 0}

    def compute():
        from games.community.friends import incoming_count

        return incoming_count(user.pk)

    return {'friend_requests_count': _lazy_nav_value(compute, 0, 'friends_nav_failed')}


def notifications_nav(request):
    """Bell badge; opening a page also answers the notifications that point to it."""
    user = _authenticated_user(request)
    if user is None:
        return {}
    match = getattr(request, 'resolver_match', None)
    url_name = (match.url_name or '') if match else ''
    if url_name and request.method == 'GET':
        try:
            from games.notifications.service import mark_read_for_page

            mark_read_for_page(user, url_name)
        except Exception:
            logger.exception('event=notifications_mark_read_failed user=%s', user.pk)

    def compute():
        from games.notifications.service import badge_count

        return badge_count(user.pk)

    return {
        'notifications_enabled': True,
        'notifications_badge': _lazy_nav_value(compute, 0, 'notifications_nav_failed'),
    }


def link_preview(request):
    """Default OpenGraph tags; a view's own ``og`` wins (see site/base.html)."""
    from games.community.preview import page_og

    return {'default_og': page_og(request)}
