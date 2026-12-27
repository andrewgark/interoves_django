"""Canonical public URL paths for section games (ladder, alphabetty, …)."""

from games.daily.catalog.alphabetty import ALPHABETTY_GAME_ID
from games.daily.catalog.ladder import LADDER_GAME_ID
from games.daily.page.section import WORD_SALAD_GAME_ID
from games.daily.registry import single_answer_game_ids

# Served at site root: /ladder/, /walls/, … (not /section/<id>/ or /games/<id>/ hub).
ROOT_SECTION_GAME_IDS = frozenset({
    LADDER_GAME_ID,
    ALPHABETTY_GAME_ID,
    WORD_SALAD_GAME_ID,
    'censorly',
    'replacements',
    'walls',
    'palindromes',
    'week_task',
}) | single_answer_game_ids()

# Opened by a share hash at /{id}/<hash>/: the weekly task and single-answer dailies.
HASH_ROUTE_GAME_IDS = tuple(sorted(frozenset({'week_task'}) | single_answer_game_ids()))

# Hub + task_group at /{id}/… (ladder/alphabetty/censorly have extra routes).
STANDARD_ROOT_SECTION_GAME_IDS = tuple(
    sorted(g for g in ROOT_SECTION_GAME_IDS if g not in (LADDER_GAME_ID, ALPHABETTY_GAME_ID, 'censorly'))
)


def is_root_section_game(game_id) -> bool:
    return game_id in ROOT_SECTION_GAME_IDS


def section_hub_path(game_id: str) -> str:
    """Hub URL for a sections-project game."""
    if is_root_section_game(game_id):
        return '/{}/'.format(game_id)
    return '/section/{}/'.format(game_id)


def section_hub_card_path(game_id: str, number) -> str:
    """Hub URL that scrolls to the card of ``number`` (``id="<game>-<number>"``).

    "Все задания" on a puzzle page leads back to where the player left the
    list. Share hashes and missing numbers get the plain hub URL.
    """
    hub = section_hub_path(game_id)
    if number is None or not str(number).isdigit():
        return hub
    return '{}#{}-{}'.format(hub, game_id, number)


def section_play_path(game_id: str, number) -> str:
    """Play URL for one published number/round."""
    if is_root_section_game(game_id):
        return '/{}/{}/'.format(game_id, number)
    return '/games/{}/{}/'.format(game_id, number)


def section_last_path(game_id: str) -> str:
    """Stable CTA URL: redirects to the latest published round at request time."""
    if is_root_section_game(game_id):
        return '/{}/last/'.format(game_id)
    return '/games/{}/last/'.format(game_id)


def section_first_path(game_id: str) -> str:
    """Newcomer entry: redirects to the free puzzle best suited to a first game."""
    return '/{}/first/'.format(game_id)


def section_progress_path(game_id: str) -> str:
    if is_root_section_game(game_id):
        return '/{}/progress/'.format(game_id)
    return '/games/{}/progress/'.format(game_id)


def section_replay_path(game_id: str, number) -> str:
    """POST endpoint for replaying one task group, next to its play URL."""
    if is_root_section_game(game_id):
        return '/{}/{}/replay/'.format(game_id, number)
    return '/games/{}/{}/replay/'.format(game_id, number)


def section_results_path(game_id: str) -> str:
    if game_id == LADDER_GAME_ID:
        return '/ladder/results/'
    if is_root_section_game(game_id):
        return '/{}/results/'.format(game_id)
    return '/section/{}/results/'.format(game_id)


def ladder_word_results_path(number) -> str:
    return '/{}/{}/results/'.format(LADDER_GAME_ID, number)
