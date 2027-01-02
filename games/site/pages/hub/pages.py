"""Main UI: hub, games folder, profile, team."""
import logging

from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from games.abyss.catalog import HUB_TEASER_NEWEST
from games.club.next_game_autumn import PHASE_CLOSED, campaign_phase
from games.daily.catalog.alphabetty import ALPHABETTY_GAME_ID
from games.daily.catalog.ladder import LADDER_GAME_ID, get_ladder_hub_context
from games.models import Game, Project
from games.sections.hub import get_desyatochki_hub_context
from games.site.http.middleware.request_timing import timing_phase
from games.site.http.request_util import redirect_keeping_query
from games.site.pages import NEW_UI_PROJECT, NEW_UI_SECTIONS_PROJECT, _project_base, _project_urls_context
from games.site.pages.game.access import _games_list_card_context, _new_folder_games
from games.site.pages.game.pages import _render_section_game_page
from games.site.pages.game.progress import _play_url_for_task_group
from games.site.pages.game.visible_games import (
    GAMES_PER_PAGE,
    mark_archive_locks,
    project_games_list,
)
from games.site.pages.hub import link_cache as hub_link_cache
from games.site.pages.hub.actor import team_for_user
from games.site.pages.hub.cards import (
    _build_hub_section_cards,
    _folder_by_slug,
    _get_ladder_game,
    _is_first_time_player,
    _ladder_latest_play_url,
    _ladder_published_numbers,
    _onboarding_game_cards,
    _onboarding_starter_salad_url,
    get_section_games,
)
from games.site.pages.hub.links import (
    MAIN_COMMUNITY_LINKS,
    MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL,
    MAIN_INTERESTING_LINKS,
    members_chat_url,
    project_desyatochki_rules_chat_url,
    project_hub_community_links,
    visible_community_links,
)

logger = logging.getLogger('games.views.new_ui')


def hub(request):
    # Phases show up in slow_request logs: the hub is the most frequent slow
    # page and its time was all "unaccounted".
    with timing_phase(request, 'hub_section_games'):
        project = Project.objects.filter(id=NEW_UI_PROJECT).first()
        section_games = get_section_games(request)
    with timing_phase(request, 'hub_daily_cards'):
        hub_groups = _build_hub_section_cards(request, team=team_for_user(request.user))
    with timing_phase(request, 'hub_next_transition'):
        live_next_transition_at = hub_link_cache.next_content_transition(
            card.get('game') for card in hub_groups['daily_hub_cards']
        )
    with timing_phase(request, 'hub_friends_today'):
        from games.community.hub import friends_today

        hub_friends_today = friends_today(request.user, hub_groups['daily_hub_cards'])
    with timing_phase(request, 'hub_abyss'):
        abyss_context = _hub_abyss_context(request)
    with timing_phase(request, 'hub_desyatochki'):
        desyatochki_games = project_games_list(request, NEW_UI_PROJECT)
        desyatochki_card = get_desyatochki_hub_context(desyatochki_games) if desyatochki_games else None
    with timing_phase(request, 'hub_onboarding'):
        show_first_visit_onboarding = _is_first_time_player(request)
        onboarding_salad_url = _onboarding_starter_salad_url(hub_groups['daily_hub_cards'])
        hub_entry_cookie = None
        if show_first_visit_onboarding:
            onboarding_salad_url, hub_entry_cookie = _hub_entry_experiment(
                request, hub_groups, onboarding_salad_url,
            )
    with timing_phase(request, 'hub_games_list'):
        games_list_context = _games_list_card_context(request)
    with timing_phase(request, 'hub_gift_banner'):
        gift_banner = _hub_gift_banner_context()
    hub_groups, abyss_context = _pair_odd_daily_card_with_abyss(hub_groups, abyss_context)
    with timing_phase(request, 'hub_render'):
        response = render(request, 'ui/hub.html', {
            'project': project,
            'section_games': section_games,
            **hub_groups,
            'desyatochki_card': desyatochki_card,
            'hub_friends_today': hub_friends_today,
            **abyss_context,
            'show_first_visit_onboarding': show_first_visit_onboarding,
            'onboarding_salad_url': onboarding_salad_url,
            **games_list_context,
            **gift_banner,
            'page_title': 'Interoves',
            'show_sections_nav': True,
            'live_next_transition_at': live_next_transition_at,
            'hub_next_release_at': live_next_transition_at,
            'hub_next_release_in': _countdown_label(live_next_transition_at),
            'show_desyatochki_pay_cta': True,
            'show_order_banner': True,
            'desyatochki_participants_chat_url': members_chat_url(MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL, request.user),
            'desyatochki_rules_participants_chat_url': members_chat_url(
                MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL, request.user,
            ),
            'community_links': visible_community_links(MAIN_COMMUNITY_LINKS, request.user),
            'interesting_links': MAIN_INTERESTING_LINKS,
            'show_donate_cta': True,
            'show_next_game_vote_cta': campaign_phase() != PHASE_CLOSED,
            **_project_urls_context(NEW_UI_PROJECT),
        })
    if hub_entry_cookie:
        from games.ops.analytics.hub_entry_experiment import set_hub_entry_cookie

        set_hub_entry_cookie(response, hub_entry_cookie)
    return response


def _hub_gift_banner_context():
    """Новогодний мини-баннер подарочной подписки, пока продаются 6 месяцев."""
    from games.club.billing.gifts.promo import new_year_deal_months, new_year_gift_on_sale

    try:
        if not new_year_gift_on_sale():
            return {}
        return {'hub_gift_banner': True, 'hub_gift_banner_deal_months': new_year_deal_months()}
    except Exception:
        logger.exception('Hub gift banner failed')
        return {}


def _hub_abyss_context(request):
    """Карточка Бездны: пока раздел закрыт, её видят только staff (и пустой)."""
    from games.abyss.catalog import hub_teaser, shared_rows
    from games.abyss.service import abyss_public, abyss_visible_to
    from games.daily.fresh import request_actor

    if not abyss_visible_to(request.user):
        return {'show_abyss': False}
    try:
        teaser = hub_teaser(**request_actor(request))
    except Exception:
        logger.exception('Hub abyss teaser failed')
        return {'show_abyss': False}
    # Всё решено — карточка остаётся (без строк), пока в Бездне есть задания.
    show = bool(teaser) or not abyss_public() or bool(shared_rows())
    return {'show_abyss': show, 'abyss_teaser': teaser}


# Бездна рядом с карточкой игры: одна из лучших нерешённых и три самые свежие.
ABYSS_HALF_TEASER_SIZE = HUB_TEASER_NEWEST + 1


def _pair_odd_daily_card_with_abyss(hub_groups, abyss_context):
    """Нечётная последняя карточка игр дня встаёт в одну строку с Бездной.

    Без Бездны она на всю ширину (``wide``), как раньше. Рядом с карточкой
    Бездна в полширины и с четырьмя строками. ``hub_teaser`` ставит самые
    свежие (до ``HUB_TEASER_NEWEST``) в конец, поэтому хвост списка — одна
    из лучших нерешённых и самые новые.
    """
    grid = hub_groups.get('daily_hub_grid_cards') or []
    if not abyss_context.get('show_abyss') or not grid or not grid[-1].get('wide'):
        return hub_groups, abyss_context
    return (
        {**hub_groups, 'daily_hub_grid_cards': grid[:-1], 'daily_hub_abyss_pair_card': {**grid[-1], 'wide': False}},
        {
            **abyss_context,
            'abyss_half': True,
            'abyss_teaser': list(abyss_context.get('abyss_teaser') or [])[-ABYSS_HALF_TEASER_SIZE:],
        },
    )


def _countdown_label(moment):
    """``H:MM:SS`` (``M:SS`` under an hour) left until ``moment``, as the hub timer ticks."""
    if moment is None:
        return ''
    from django.utils import timezone

    left = max(0, int((moment - timezone.now()).total_seconds() + 0.999))
    hours, rest = divmod(left, 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes}:{seconds:02d}'


def _hub_entry_experiment(request, hub_groups, onboarding_salad_url):
    """First-time player's hub arm (no DB write); the ``first`` arm links newcomer puzzles.

    Returns (banner URL, arm or None when the arm cookie must not be set).
    Never breaks the hub.
    """
    from games.ops.analytics.hub_entry_experiment import apply_newcomer_entry_links, hub_entry_arm
    from games.ops.analytics.identity import gameplay_anon_key
    from games.sections.paths import section_first_path

    try:
        variant, needs_cookie = hub_entry_arm(
            request, user=request.user, anon_key=gameplay_anon_key(request),
        )
    except Exception:
        logger.exception('hub entry experiment arm failed')
        return onboarding_salad_url, None
    if variant == 'first':
        apply_newcomer_entry_links(hub_groups['daily_hub_cards'])
        onboarding_salad_url = section_first_path('salad')
    return onboarding_salad_url, (variant if needs_cookie else None)


def start(request):
    """Focused landing page for first-time and advertising traffic.

    Which game is recommended first is an A/B test
    (games.ops.analytics.start_experiment); the others stay as alternatives.
    """
    from games.ops.analytics.identity import gameplay_anon_key
    from games.ops.analytics.start_experiment import start_variant

    project = Project.objects.filter(id=NEW_UI_PROJECT).first()
    hub_groups = _build_hub_section_cards(request, team=team_for_user(request.user))
    onboarding_cards = _onboarding_game_cards(hub_groups['daily_hub_cards'])
    variant = start_variant(user=request.user, anon_key=gameplay_anon_key(request))
    primary = next((card for card in onboarding_cards if card['id'] == variant), None)
    if primary is None and onboarding_cards:
        primary = onboarding_cards[0]

    return render(request, 'site/start.html', {
        'project': project,
        'onboarding_primary_card': primary,
        'onboarding_alternative_cards': [card for card in onboarding_cards if card is not primary],
        'start_variant': primary['analytics_game'] if primary else '',
        'page_title': 'С чего начать',
        'show_sections_nav': False,
        'focused_header': True,
        **_project_urls_context(NEW_UI_PROJECT),
    })


def folder(request, slug):
    folder = _folder_by_slug(slug)
    if not folder:
        raise Http404()
    if folder['type'] == 'games':
        return _new_folder_games(request)
    raise Http404()


def project_hub(request, project_id):
    """Entry point for project-scoped UI, e.g. /glowbyte/"""
    project_id = (project_id or '').strip()
    project = get_object_or_404(Project, id=project_id)
    base = _project_base(project.id)
    project_games = project_games_list(request, project.id)
    desyatochki_card = get_desyatochki_hub_context(project_games, base=base) if project_games else None
    return render(request, 'ui/hub.html', {
        'project': project,
        'desyatochki_card': desyatochki_card,
        'section_games': [],
        'page_title': project.id,
        'show_sections_nav': False,
        **_games_list_card_context(request),
        'community_links': project_hub_community_links(project.id, request.user),
        'desyatochki_rules_participants_chat_url': project_desyatochki_rules_chat_url(project.id, request.user),
        **_project_urls_context(project.id),
    })


def project_folder_games(request, project_id):
    """Games list inside a project scope, e.g. /glowbyte/games/ (same UI as /games/)."""
    project_id = (project_id or '').strip()
    project = get_object_or_404(Project, id=project_id)

    all_games = project_games_list(request, project.id)
    card_ctx = _games_list_card_context(request)

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        from django.core.paginator import Paginator

        paginator = Paginator(all_games, GAMES_PER_PAGE)
        # get_page() turns junk into page 1 instead of raising.
        games_page = paginator.get_page(request.GET.get('page', 1))
        page = games_page.number
        mark_archive_locks(request, games_page.object_list)
        games_html = render(request, 'ui/games_list_items.html', {
            'games': games_page,
            'game_list_offset': (page - 1) * GAMES_PER_PAGE,
            **card_ctx,
            **_project_urls_context(project.id),
        }).content.decode('utf-8')
        return JsonResponse({
            'games_html': games_html,
            'page': page,
            'has_next': games_page.has_next(),
            'total_pages': paginator.num_pages,
            'total_games': len(all_games),
        })

    return render(request, 'ui/folder_games.html', {
        'project': project,
        'games': mark_archive_locks(request, all_games[:GAMES_PER_PAGE]),
        'total_games': len(all_games),
        'games_per_page': GAMES_PER_PAGE,
        'page_title': 'Десяточки',
        **card_ctx,
        'section_games': [],
        'show_sections_nav': False,
        **_project_urls_context(project.id),
    })


def ladder_today_page(request):
    """Редирект на сегодняшнюю (или последнюю опубликованную) Лесенку."""
    ladder_game = _get_ladder_game()
    if not ladder_game:
        raise Http404()
    team = team_for_user(request.user)
    if not ladder_game.has_access('see_game_preview', team=team):
        raise Http404()
    ctx = get_ladder_hub_context(
        ladder_game,
        published_numbers=_ladder_published_numbers(ladder_game),
    )
    cta_number = ctx.get('ladder_cta_number')
    if not cta_number:
        return redirect('ui_ladder_hub')
    return redirect(_play_url_for_task_group(ladder_game, cta_number))


def ladder_last_page(request):
    """Редирект на последнюю опубликованную Лесенку."""
    ladder_game = _get_ladder_game()
    if not ladder_game:
        raise Http404()
    team = team_for_user(request.user)
    if not ladder_game.has_access('see_game_preview', team=team):
        raise Http404()
    play_url = _ladder_latest_play_url(ladder_game)
    if not play_url:
        return redirect_keeping_query(request, 'ui_ladder_hub')
    return redirect_keeping_query(request, play_url)


def section_last_page(request, game_id):
    """Редирект на последний круг раздела (walls / week_task / …)."""
    if game_id in (LADDER_GAME_ID, ALPHABETTY_GAME_ID):
        raise Http404()
    project = Project.objects.filter(id=NEW_UI_SECTIONS_PROJECT).first()
    if not project:
        raise Http404()
    game = Game.objects.filter(project=project, id=game_id).first()
    if not game:
        raise Http404()
    team = team_for_user(request.user)
    if not game.has_access('see_game_preview', team=team):
        raise Http404()
    from games.sections.hub import _newest_task_group_links
    from games.sections.paths import section_hub_path, section_play_path

    links = list(_newest_task_group_links(game))
    if not links:
        return redirect_keeping_query(request, section_hub_path(game.id))
    return redirect_keeping_query(request, section_play_path(game.id, links[0].number))


def ladder_hub_page(request):
    """Архив лесенок: /ladder/ (канонический URL вместо /games/ladder/ и /section/ladder/)."""
    return _render_section_game_page(request, LADDER_GAME_ID)


__all__ = [
    'hub',
    'start',
    'folder',
    'project_hub',
    'project_folder_games',
    'ladder_today_page',
    'ladder_last_page',
    'section_last_page',
    'ladder_hub_page',
]

