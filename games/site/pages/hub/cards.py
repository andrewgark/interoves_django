"""Main UI: hub, games folder, profile, team."""
import logging

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from games.daily.catalog.ladder import (
    LADDER_GAME_ID,
)
from games.daily.page.archive import (
    build_daily_archive_items,
    refresh_daily_archive_context,
)
from games.daily.page.section import (
    MOSCOW,
    WORD_SALAD_GAME_ID,
    filter_published_links,
    is_scheduled_game,
    publish_at_for,
    scheduled_number_is_public,
    visible_links,
)
from games.daily.registry import get_daily_game
from games.identity import has_profile
from games.models import (
    Attempt,
    Game,
    GameTaskGroup,
    HintAttempt,
    PlayerCompletedGame,
    PlayerStartedGame,
    Project,
    Task,
)
from games.ops.analytics.identity import (
    browser_anon_key,
    is_valid_anon_key,
)
from games.puzzles.raddle.engine import ladder_title
from games.puzzles.salad.rules import archive_card_parts as word_salad_archive_card_parts
from games.sections.hub import (
    HUB_DAILY_SECTION_IDS,
    HUB_FROM_DESYATOCHKI_SECTION_IDS,
    ONBOARDING_GAME_IDS,
    ONBOARDING_GAME_META,
    SECTION_HUB_META,
    get_scheduled_section_hub_card,
    get_training_section_hub_context,
    hidden_before_first_day,
)
from games.site.pages import (
    NEW_UI_SECTIONS_PROJECT,
    _anon_key_from_request,
    _get_play_mode,
)
from games.site.pages.game.progress import (
    _game_page_progress_context,
    _game_task_group_links,
    _play_url_for_task_group,
    _resolve_game_page_actor,
    _task_group_progress_payload,
    _task_group_results_url,
)
from games.site.pages.hub import link_cache as hub_link_cache
from games.site.session.play_mode import effective_play_mode
from games.site.ui_copy import LANG_EN, game_has_english

logger = logging.getLogger('games.views.new_ui')

# Один общий раздел «Десяточки» (игры из project main); остальные — по одной игре из project sections.
NEW_UI_FOLDERS = [
    {
        'slug': 'games',
        'title': 'Десяточки',
        'description': 'Командные сложные игры, в которых можно пользоваться интернетом',
        'type': 'games',
    },
]


# Same order as hub "Задания из Десяточек" (replacements → walls → palindromes).
_SECTION_NAV_ORDER = {
    game_id: i for i, game_id in enumerate(HUB_FROM_DESYATOCHKI_SECTION_IDS)
}


def get_section_games(request):
    """Публичные дополнительные разделы с доступом на превью для навигации."""
    project = Project.objects.filter(id=NEW_UI_SECTIONS_PROJECT).first()
    if not project:
        return []
    team = None
    if has_profile(request.user):
        team = request.user.profile.team_on
    games_list = [
        g for g in Game.objects.filter(
            project=project,
            id__in=HUB_FROM_DESYATOCHKI_SECTION_IDS,
        )
        if g.has_access('see_game_preview', team=team)
    ]
    return sorted(games_list, key=lambda g: _SECTION_NAV_ORDER.get(g.id, 99))


def _hub_section_task_group_links(game):
    """Круги раздела для списка на странице — новые сверху."""
    qs = (
        GameTaskGroup.objects.filter(game=game)
        .select_related('task_group')
        .annotate(n_tasks=Count('task_group__tasks', filter=Q(task_group__tasks__is_removed=False)))
    )
    if is_scheduled_game(game.id):
        return visible_links(qs, game, reverse=True)
    return GameTaskGroup.order_queryset_by_number(qs, reverse=True)


def _build_hub_section_cards(request, *, team):
    """Карточки разделов на главной, сгруппированные для двух блоков."""
    project = Project.objects.filter(id=NEW_UI_SECTIONS_PROJECT).first()
    by_id = {}
    if project:
        card_ids = (*HUB_DAILY_SECTION_IDS, *HUB_FROM_DESYATOCHKI_SECTION_IDS)
        games_by_id = Game.objects.filter(id__in=card_ids, project=project).in_bulk()
        for game_id in card_ids:
            game = games_by_id.get(game_id)
            if not game or not game.has_access('see_game_preview', team=team):
                continue
            if hidden_before_first_day(game):
                continue
            if is_scheduled_game(game_id):
                card = get_scheduled_section_hub_card(
                    game,
                    published_numbers=hub_link_cache.published_numbers(game),
                )
            else:
                # Training sections have no release schedule: the whole card
                # is shared. Copy it, because the actor fields go on top.
                card = dict(hub_link_cache.cached(
                    ('training_card', game_id),
                    lambda game=game: get_training_section_hub_context(game),
                ))
                card['game'] = game
            play_mode, _ = _get_play_mode(request, game.project_id)
            play_mode = effective_play_mode(play_mode, game, user=request.user)
            card.update(_game_page_progress_context(request, game, play_mode))
            # An English section (the advent hunt) has an English card on the
            # Russian main page too: «Today's Puzzle», «All puzzles».
            if game_has_english(game_id):
                card['ui_lang'] = LANG_EN
            # The newest game wears NEW (SECTION_HUB_META['new_label']).
            new_label = (SECTION_HUB_META.get(game_id) or {}).get('new_label')
            if new_label:
                card['new_label'] = new_label
            # The streak is rendered from the initial response, so project the
            # CTA's solved state here as well instead of waiting for one JSON
            # request per card after the page has loaded.
            if card.get('cta_number') and card.get('load_task_group_progress'):
                actor_team, actor_user, anon_key = _resolve_game_page_actor(request, play_mode)
                try:
                    cta_number = str(card['cta_number'])
                    links = [
                        link for link in hub_link_cache.visible_game_links(game)
                        if str(link.number) == cta_number
                    ]
                    if links:
                        progress = _task_group_progress_payload(
                            game, links, team=actor_team, user=actor_user,
                            anon_key=anon_key,
                            mode=game.get_current_mode(Attempt(time=timezone.now())),
                        )
                        card['is_solved'] = bool(
                            (progress.get(cta_number) or {}).get('is_fully_solved')
                        )
                        card['progress_embedded'] = True
                except Exception:
                    logger.exception('Hub task-group progress failed; using JSON fallback game=%s', game.id)
            by_id[game_id] = card

    from games.daily.timing.streak import daily_streaks_for_actor
    streak_kwargs = {'games': [card['game'] for card in by_id.values() if card.get('game')]}
    if request.user.is_authenticated:
        streak_kwargs['user'] = request.user
    else:
        streak_kwargs['anon_key'] = _anon_key_from_request(request)
    streaks = daily_streaks_for_actor(**streak_kwargs)
    for card in by_id.values():
        card['streak'] = streaks.get(str(card.get('id')), 0)

    daily = []
    for game_id in ONBOARDING_GAME_IDS:
        if game_id not in by_id:
            continue
        card = by_id[game_id]
        card['onboarding_badge'] = ONBOARDING_GAME_META[game_id]['badge']
        daily.append(card)
    from_desyatochki = [
        by_id[i] for i in HUB_FROM_DESYATOCHKI_SECTION_IDS if i in by_id
    ]
    daily_grid = [by_id[i] for i in HUB_DAILY_SECTION_IDS if i in by_id]
    # Two columns: an odd last card takes the whole row instead of half of it.
    if len(daily_grid) % 2 == 1 and len(daily_grid) > 1:
        daily_grid[-1]['wide'] = True
    return {
        'daily_hub_cards': daily,
        'daily_hub_primary_card': None,
        'daily_hub_secondary_cards': [],
        'daily_hub_grid_cards': daily_grid,
        'from_desyatochki_hub_cards': from_desyatochki,
        'hub_section_cards': daily_grid + from_desyatochki,
    }


def _onboarding_game_cards(daily_hub_cards):
    """Cards for the focused /start/ page: one is recommended, the rest are alternatives."""
    from games.sections.paths import section_first_path

    cards_by_id = {card['id']: card for card in daily_hub_cards}
    cards = []
    for game_id in ONBOARDING_GAME_IDS:
        source = cards_by_id.get(game_id)
        if source is None:
            continue
        meta = ONBOARDING_GAME_META[game_id]
        cards.append({
            'id': game_id,
            'ph_icon': source.get('ph_icon', ''),
            'title': meta['title'],
            'analytics_game': meta['analytics_game'],
            'badge': meta['badge'],
            'description': meta['description'],
            'duration': meta['duration'],
            'cta_label': meta['cta_label'],
            'start_title': meta['start_title'],
            'start_description': meta['start_description'],
            'start_duration': meta['start_duration'],
            # /first/ picks a free puzzle of suitable difficulty at request
            # time (games.daily.entry); today's one may be a 5★ puzzle.
            'play_url': section_first_path(game_id),
        })
    return cards


def _onboarding_starter_salad_url(daily_hub_cards):
    """Configured beginner Salad when public, otherwise the stable latest URL."""
    from games.sections.paths import section_last_path, section_play_path

    fallback = section_last_path(WORD_SALAD_GAME_ID)
    starter_number = str(
        getattr(settings, 'ONBOARDING_STARTER_SALAD_ID', '') or ''
    ).strip()
    if not starter_number:
        return fallback
    salad_card = next(
        (card for card in daily_hub_cards if card['id'] == WORD_SALAD_GAME_ID),
        None,
    )
    published_numbers = {
        str(number) for number in salad_card.get('published_numbers', set())
    } if salad_card else set()
    if not salad_card or starter_number not in published_numbers:
        return fallback
    return section_play_path(WORD_SALAD_GAME_ID, starter_number)


def _has_gameplay_history(**actor):
    """Modern analytics rows plus legacy interactions predating game_start."""
    if PlayerStartedGame.objects.filter(**actor).exists():
        return True
    if PlayerCompletedGame.objects.filter(**actor).exists():
        return True
    if Attempt.manager.filter(skip=False, **actor).exists():
        return True
    return HintAttempt.objects.filter(**actor).exists()


def _anonymous_gameplay_history(anon_key):
    anon_key = str(anon_key or '').strip()
    if not is_valid_anon_key(anon_key):
        return False
    actor = {
        'anon_key': anon_key,
        'team__isnull': True,
        'user__isnull': True,
    }
    return _has_gameplay_history(**actor)


def _is_first_time_player(request):
    """Whether this account/browser has no modern or legacy gameplay history."""
    if request.user.is_authenticated:
        # Do not require the actor columns to be exclusive here: some historic
        # team Attempts kept both the team and the submitting user.
        if _has_gameplay_history(user=request.user):
            return False
        # Registration and the optional anon-progress merge are separate
        # requests. Honour this browser's cookie in between so onboarding does
        # not flash back immediately after a player signs up.
        return not _anonymous_gameplay_history(browser_anon_key(request))

    return not _anonymous_gameplay_history(_anon_key_from_request(request))


def _get_ladder_game():
    return (
        Game.objects.filter(id=LADDER_GAME_ID, project_id=NEW_UI_SECTIONS_PROJECT)
        .first()
    )


def _sections_hub_url(game_id):
    """Canonical public URL for a sections-project game hub."""
    from games.sections.paths import section_hub_path
    return section_hub_path(game_id)


def _published_numbers(game):
    return {link.number for link in filter_published_links(_game_task_group_links(game), game)}


def _daily_archive_context(request, game, links, *, completed_numbers=(), status_by_key=None,
                           locked_keys=()):
    """Adapt section placements to the neutral reusable archive component."""
    meta = SECTION_HUB_META.get(game.id) or {}
    definition = get_daily_game(game.id)
    game_label = (
        definition.title if definition is not None
        else meta.get('title') or game.name
    )
    items = build_daily_archive_items(
        links,
        game_id=game.id,
        publish_at_for_number=lambda number: publish_at_for(game, number),
        href_for_number=lambda number: _play_url_for_task_group(game, number),
        timezone_name=MOSCOW,
    )
    return refresh_daily_archive_context(
        request, items=items, game_id=game.id,
        game_label=game_label,
        completed_keys={str(number) for number in completed_numbers},
        status_by_key=status_by_key,
        locked_keys=locked_keys,
        end_date=_schedule_end_date(game),
    )


def _schedule_end_date(game):
    """Last day of a game that runs for a fixed period (the advent), else None."""
    from games.daily.page.section import schedule_for

    end_date = getattr(schedule_for(game.id), 'end_date', None)
    return end_date(game) if end_date else None


def _add_daily_completion_statuses(request, game, rows, links):
    """Add the small flame state shown next to a solved daily task."""
    from games.daily.timing.streak import daily_completion_statuses_for_actor

    _team, user, anon_key = _resolve_game_page_actor(request, 'personal')
    try:
        statuses = daily_completion_statuses_for_actor(
            game=game, links=links, user=user, anon_key=anon_key,
        )
    except Exception:
        logger.exception('Daily completion statuses failed for game=%s', game.id)
        statuses = {}
    by_number = {}
    for link in links:
        game_link = link[1] if isinstance(link, tuple) else link
        number = link[0] if isinstance(link, tuple) else link.number
        status = statuses.get(game_link.task_group_id)
        if status:
            by_number[str(number)] = status
    for row in rows:
        row['daily_completion_status'] = by_number.get(str(row.get('number')))
    return rows


def _ladder_published_numbers(game):
    return _published_numbers(game)


def _ladder_latest_play_url(game):
    """URL of the newest published ladder, or None if none exist yet."""
    numbers = [
        int(n) for n in _published_numbers(game)
        if str(n).isdigit() and scheduled_number_is_public(game, n)
    ]
    if not numbers:
        return None
    return _play_url_for_task_group(game, max(numbers))


def _ladder_task_group_rows(
    task_groups,
    game,
    *,
    today_number=None,
    today_prefix='Сегодня',
    item_label='Лесенка',
):
    task_groups = list(task_groups)
    from games.daily.difficulty.core import get_cached_game_difficulties
    difficulties = get_cached_game_difficulties(task_groups)
    from games.task_group.likes_meta import like_totals_by_task_group_id
    like_totals = like_totals_by_task_group_id(p.task_group_id for p in task_groups)
    # Название карточки, как в Бездне: у Лесенки — её шапка, у Салатика — тема.
    # Номер тогда уходит в строку под названием.
    card_by_task_group = {}
    if game.id == LADDER_GAME_ID:
        raddle_tasks = (
            Task.objects.filter(
                task_group_id__in=[p.task_group_id for p in task_groups],
                task_type='raddle',
            )
            .visible()
            .only('id', 'task_group_id', 'task_type', 'checker_data', 'answer', 'tags')
            .order_by('task_group_id', 'id')
        )
        for task in raddle_tasks:
            if task.task_group_id in card_by_task_group:
                continue
            card_by_task_group[task.task_group_id] = {
                'title': ladder_title(task), 'author': _task_author(task),
            }

    if game.id == WORD_SALAD_GAME_ID:
        salad_tasks = (
            Task.objects.filter(
                task_group_id__in=[p.task_group_id for p in task_groups],
                task_type='word_salad',
            )
            .visible()
            .only('id', 'task_group_id', 'checker_data', 'theme', 'tags')
            .order_by('task_group_id', 'id')
        )
        for task in salad_tasks:
            if task.task_group_id in card_by_task_group:
                continue
            theme, words_label = word_salad_archive_card_parts(task)
            card_by_task_group[task.task_group_id] = {
                'title': theme, 'author': _task_author(task), 'extra': words_label,
            }

    rows = []
    for p in task_groups:
        is_today = today_number is not None and str(p.number) == str(today_number)
        title = '{} №{}'.format(item_label, p.number)
        published_at = publish_at_for(game, p.number)
        card = card_by_task_group.get(p.task_group_id) or {}
        rows.append({
            'task_group': p.task_group,
            'game': game,
            'number': p.number,
            'publish_date': published_at.astimezone(MOSCOW).date() if published_at else None,
            'n_tasks': p.n_tasks,
            'n_solved': None,
            'play_url': _play_url_for_task_group(game, p.number),
            'results_url': _task_group_results_url(game, p.number),
            'is_fully_solved': False,
            'is_today': is_today,
            'row_class': 'new-task--today' if is_today else '',
            'title': title,
            'progress_text': None,
            **archive_card_fields(
                card.get('title'), p.number, author=card.get('author'), extra=card.get('extra'),
            ),
            'difficulty': difficulties.get(p.pk),
            'like_totals': like_totals.get(p.task_group_id),
        })
    return rows


def archive_card_fields(title, number, *, author='', extra=''):
    """Поля карточки архива: своё название, а номер — рядом с датой.

    Без своего названия карточка остаётся «Лесенка №155» и номер второй
    раз не пишем.
    """
    title = ' '.join(str(title or '').split())
    return {
        'card_title': title,
        'card_number': '№{}'.format(number) if title else '',
        'card_author': ' '.join(str(author or '').split()),
        'card_extra': extra or '',
    }


def _task_author(task):
    from games.site.http.tags.filters import public_author

    tags = task.tags if isinstance(task.tags, dict) else {}
    return public_author(tags.get('author'))


def _folder_by_slug(slug):
    for f in NEW_UI_FOLDERS:
        if f['slug'] == slug:
            return f
    return None


__all__ = [
    'NEW_UI_FOLDERS',
    '_SECTION_NAV_ORDER',
    'get_section_games',
    '_hub_section_task_group_links',
    '_build_hub_section_cards',
    '_onboarding_game_cards',
    '_onboarding_starter_salad_url',
    '_has_gameplay_history',
    '_anonymous_gameplay_history',
    '_is_first_time_player',
    '_get_ladder_game',
    '_sections_hub_url',
    '_published_numbers',
    '_daily_archive_context',
    '_add_daily_completion_statuses',
    '_ladder_published_numbers',
    '_ladder_latest_play_url',
    '_ladder_task_group_rows',
    'archive_card_fields',
    '_folder_by_slug',
]
