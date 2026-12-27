"""Root-level URL routes for sections-project games (/walls/, …)."""

from django.urls import path, re_path
from django.views.generic import RedirectView

from games.sections.paths import HASH_ROUTE_GAME_IDS, STANDARD_ROOT_SECTION_GAME_IDS
from games.site.views.pages import ui

_SECTION_GAME_ID_RE = '|'.join(STANDARD_ROOT_SECTION_GAME_IDS)
_RESULTS_GAME_ID_RE = 'ladder|alphabetty|' + _SECTION_GAME_ID_RE
_HASH_GAME_ID_RE = '|'.join(HASH_ROUTE_GAME_IDS)


def section_root_urlpatterns(
    *,
    section_game_url_name='ui_section_game',
    section_results_url_name='ui_section_results',
    task_group_url_name='ui_section_task_group',
):
    """URL patterns to merge before /games/<id>/ hub routes and /games/<id>/<number>/ play."""
    # Every page here needs a ui_/new_ name: the nav context processors
    # (bell, profile badges) skip pages whose route has none.
    prefix = 'ui' if section_game_url_name.startswith('ui_') else 'new'
    section_last_url_name = prefix + '_section_last'
    salad_timing_url_name = prefix + '_salad_timing'
    patterns = [
        path(
            'salad/<str:task_group_number>/timing/',
            ui.daily_solve_timing,
            {'game_id': 'salad'},
            name=salad_timing_url_name,
        ),
        path(
            'word_salad/',
            RedirectView.as_view(url='/salad/', permanent=True, query_string=True),
        ),
        path(
            'word_salad/<path:rest>',
            RedirectView.as_view(url='/salad/%(rest)s', permanent=True, query_string=True),
        ),
        path(
            'games/word_salad/',
            RedirectView.as_view(url='/salad/', permanent=True, query_string=True),
        ),
        path(
            'games/word_salad/<path:rest>',
            RedirectView.as_view(url='/salad/%(rest)s', permanent=True, query_string=True),
        ),
        path(
            'section/word_salad/',
            RedirectView.as_view(url='/salad/', permanent=True, query_string=True),
        ),
        path(
            'section/word_salad/<path:rest>',
            RedirectView.as_view(url='/salad/%(rest)s', permanent=True, query_string=True),
        ),
        re_path(
            r'^(?P<game_id>' + _RESULTS_GAME_ID_RE + r')/results/$',
            ui.section_results_page,
            name=section_results_url_name,
        ),
        re_path(
            r'^(?P<game_id>' + _RESULTS_GAME_ID_RE + r')/(?P<number>\d+(?:\.\d+)?)/results/$',
            ui.section_task_results_page,
            name=prefix + '_section_task_results',
        ),
        re_path(
            r'^(?P<game_id>' + _HASH_GAME_ID_RE + r')/(?P<number>[a-f0-9]{16,32})/results/$',
            ui.section_task_results_page,
            name=prefix + '_section_task_results_by_key',
        ),
        path(
            'section/ladder/results/',
            RedirectView.as_view(url='/ladder/results/', permanent=True, query_string=True),
        ),
        re_path(
            r'^section/(?P<game_id>' + _RESULTS_GAME_ID_RE + r')/results/$',
            RedirectView.as_view(url='/%(game_id)s/results/', permanent=True, query_string=True),
        ),
        path(
            'section/ladder/',
            RedirectView.as_view(url='/ladder/', permanent=True, query_string=True),
        ),
        path(
            'section/ladder/<path:rest>',
            RedirectView.as_view(url='/ladder/%(rest)s', permanent=True, query_string=True),
        ),
        path(
            'section/alphabetty/',
            RedirectView.as_view(url='/alphabetty/', permanent=True, query_string=True),
        ),
        path(
            'section/alphabetty/<path:rest>',
            RedirectView.as_view(url='/alphabetty/%(rest)s', permanent=True, query_string=True),
        ),
        re_path(
            r'^section/(?P<game_id>' + _SECTION_GAME_ID_RE + r')/$',
            RedirectView.as_view(url='/%(game_id)s/', permanent=True, query_string=True),
        ),
        re_path(
            r'^section/(?P<game_id>' + _SECTION_GAME_ID_RE + r')/(?P<rest>.+)$',
            RedirectView.as_view(url='/%(game_id)s/%(rest)s', permanent=True, query_string=True),
        ),
        re_path(
            r'^(?P<game_id>' + _SECTION_GAME_ID_RE + r')/$',
            ui.section_game_page,
            name=section_game_url_name,
        ),
        re_path(
            r'^(?P<game_id>' + _SECTION_GAME_ID_RE + r')/last/$',
            ui.section_last_page,
            name=section_last_url_name,
        ),
        re_path(
            r'^(?P<game_id>' + _SECTION_GAME_ID_RE + r')/(?P<task_group_number>\d+(?:\.\d+)?)/$',
            ui.task_group_page,
            name=task_group_url_name,
        ),
        re_path(
            r'^(?P<game_id>' + _HASH_GAME_ID_RE + r')/(?P<task_group_number>[a-f0-9]{16,32})/$',
            ui.task_group_page,
            name=task_group_url_name + '_by_key',
        ),
        re_path(
            r'^(?P<game_id>' + _HASH_GAME_ID_RE + r')/(?P<task_group_number>[a-f0-9]{16,32})/replay/$',
            ui.replay_start,
        ),
        re_path(
            r'^(?P<game_id>' + _HASH_GAME_ID_RE + r')/(?P<task_group_number>[a-f0-9]{16,32})/replay/exit/$',
            ui.replay_exit,
        ),
        re_path(
            r'^(?P<game_id>' + _SECTION_GAME_ID_RE + r')/(?P<task_group_number>\d+(?:\.\d+)?)/replay/$',
            ui.replay_start,
        ),
        # The page's «вернуться к первому решению» posts here
        # (replay_exit_url_for_task_group); without it the exit was a 404.
        re_path(
            r'^(?P<game_id>' + _SECTION_GAME_ID_RE + r')/(?P<task_group_number>\d+(?:\.\d+)?)/replay/exit/$',
            ui.replay_exit,
        ),
    ]

    for game_id in STANDARD_ROOT_SECTION_GAME_IDS:
        patterns += [
            path(
                '{}/<str:task_group_number>/timing/'.format(game_id),
                ui.daily_solve_timing,
                {'game_id': game_id},
            ),
            path(
                '{}/progress/'.format(game_id),
                ui.game_task_group_progress,
                {'game_id': game_id},
            ),
            path(
                '{}/live-state/'.format(game_id),
                ui.task_group_live_state,
                {'game_id': game_id},
            ),
            path(
                'games/{}/live-state/'.format(game_id),
                ui.task_group_live_state,
                {'game_id': game_id},
            ),
            path(
                'games/{}/'.format(game_id),
                RedirectView.as_view(url='/{}/'.format(game_id), permanent=True, query_string=True),
            ),
            re_path(
                r'^games/{}/(?P<rest>.+)$'.format(game_id),
                RedirectView.as_view(url='/{}/%(rest)s'.format(game_id), permanent=True, query_string=True),
            ),
        ]

    return patterns
