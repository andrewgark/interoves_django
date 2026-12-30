"""Canonical metadata for games with the daily-game lifecycle.

This registry is the canonical declaration point for daily-game identity,
capabilities, schedules, and shared adapter keys.  Game-specific mechanics
remain in their own modules; shared lifecycle code resolves them through this
registry instead of growing new game-id branches.
"""

from __future__ import annotations

from dataclasses import dataclass

from games.daily.page.section import (
    ADVENT_SCHEDULE,
    ALPHABETTY_SCHEDULE,
    CENSORLY_SCHEDULE,
    CRYPTIC_SCHEDULE,
    LADDER_SCHEDULE,
    POROSHKI_SCHEDULE,
    WORD_SALAD_SCHEDULE,
    DailySchedule,
)

# A game with its own task type, page and adapters (Лесенка, Салатик…).
MECHANICS_OWN = 'own'
# One ordinary task a day with a single answer (адвент, Криптики): shared
# pages and the simple-daily share card, no game-specific adapters.
MECHANICS_SINGLE_ANSWER = 'single_answer'


@dataclass(frozen=True)
class DailyGameCapabilities:
    """Shared lifecycle features available to a daily game."""

    timing: bool = True
    archive: bool = True
    statistics: bool = True
    share_card: bool = True
    aggregate_results: bool = True
    # Once a release is out, delete progress made before it (testers).
    release_reset: bool = True
    # The clock starts with the first submitted word, not on page open: only a
    # start the page marks as that word (or a solve with attempts) may create
    # the timing row. A tab left open across a progress reset restarted the
    # clock at once, and the player's idle time before the new first word
    # counted (Алфавитка №143, 2026-12-21).
    timer_starts_with_first_word: bool = False


@dataclass(frozen=True)
class DailyGameDefinition:
    """Stable identity and shared capabilities of one daily game."""

    game_id: str
    task_type: str | None
    title: str
    short_title: str
    pager_label: str
    schedule: DailySchedule
    mechanics: str = MECHANICS_OWN
    title_en: str = ''
    # One edition's name in the singular, where the section's own name (Game.name)
    # is a plural: «Криптик №14» in «Криптики». Empty: the game's name.
    edition_title: str = ''
    # Hints come one by one from the 💡 button by «Проверить» (games.daily.bulb_hints),
    # not as the Десяточка list under the task.
    bulb_hints_key: str | None = None
    # Heading of the popular wrong answers in a single-answer game's statistics;
    # empty: «Популярные неверные ответы».
    statistics_guesses_title: str = ''
    # Players who solved may propose another answer (games.gameplay.answer_suggestions).
    answer_suggestions: bool = False
    difficulty_adapter_key: str | None = None
    difficulty_solo_refresh: bool = False
    leaderboard_metric: str = 'time'
    heavy_payload: bool = False
    channel_post_key: str | None = None
    # /support console page; default /support/<game_id>/.
    support_path: str = ''
    capabilities: DailyGameCapabilities = DailyGameCapabilities()
    # The month list shows a solved day's answer under its title. Off where
    # the answer is the board itself (Лесенка, Салатик).
    archive_shows_answers: bool = False
    results_adapter_key: str | None = None
    projection_adapter_key: str | None = None
    completion_adapter_key: str | None = None
    recheck_adapter_key: str | None = None
    board_adapter_key: str | None = None
    share_adapter_key: str | None = None
    statistics_adapter_key: str | None = None

    @property
    def support_url_path(self) -> str:
        return self.support_path or '/support/{}/'.format(self.game_id)

    def __post_init__(self):
        """Reject definitions that advertise unsupported shared features."""
        if self.mechanics == MECHANICS_SINGLE_ANSWER:
            if self.task_type is not None:
                raise ValueError('single-answer daily game {} has no task type'.format(self.game_id))
            return
        if not self.task_type:
            raise ValueError('daily game {} needs a task type'.format(self.game_id))
        required_keys = (
            ('statistics', self.capabilities.statistics, self.statistics_adapter_key),
            ('results', self.capabilities.aggregate_results, self.results_adapter_key),
            ('share card', self.capabilities.share_card, self.share_adapter_key),
        )
        for feature, enabled, adapter_key in required_keys:
            if enabled and not adapter_key:
                raise ValueError(
                    'daily game {} enables {} but declares no adapter'.format(
                        self.game_id,
                        feature,
                    )
                )


class DailyGameRegistry:
    """Immutable lookup table for registered daily games."""

    def __init__(self, definitions: tuple[DailyGameDefinition, ...]):
        for definition in definitions:
            if definition.game_id != definition.schedule.game_id:
                raise ValueError(
                    'daily game id must match its schedule game id: {}'.format(
                        definition.game_id,
                    )
                )
        by_id = {definition.game_id: definition for definition in definitions}
        if len(by_id) != len(definitions):
            raise ValueError('daily game ids must be unique')
        task_types = [definition.task_type for definition in definitions if definition.task_type]
        if len(set(task_types)) != len(task_types):
            raise ValueError('daily task types must be unique')
        self._definitions = tuple(definitions)
        self._by_id = by_id

    def all(self) -> tuple[DailyGameDefinition, ...]:
        return self._definitions

    def single_answer(self) -> tuple[DailyGameDefinition, ...]:
        return tuple(d for d in self._definitions if d.mechanics == MECHANICS_SINGLE_ANSWER)

    def get(self, game_id: str | None) -> DailyGameDefinition | None:
        if not game_id:
            return None
        return self._by_id.get(str(game_id))

    def require(self, game_id: str) -> DailyGameDefinition:
        definition = self.get(game_id)
        if definition is None:
            raise KeyError('unknown daily game: {}'.format(game_id))
        return definition


# In the order of the home page cards: reports, reminders and reviews list
# the games in this order. Криптик is fourth, ahead of Алфавитка; Порошки
# take the advent's place next to Алфавитка, the advent goes last.
DAILY_GAME_REGISTRY = DailyGameRegistry((
    DailyGameDefinition(
        game_id=LADDER_SCHEDULE.game_id,
        task_type='raddle',
        title='Лесенка',
        title_en='Ladder',
        short_title='Лесенка',
        pager_label='лесенками',
        schedule=LADDER_SCHEDULE,
        board_adapter_key='raddle',
        share_adapter_key='ladder',
        statistics_adapter_key='ladder',
        results_adapter_key='ladder',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        difficulty_adapter_key='ladder',
        channel_post_key='ladder',
        support_path='/support/ladders/',
    ),
    DailyGameDefinition(
        game_id=WORD_SALAD_SCHEDULE.game_id,
        task_type='word_salad',
        title='Салатик',
        title_en='Salad',
        short_title='Салатик',
        pager_label='салатиками',
        schedule=WORD_SALAD_SCHEDULE,
        board_adapter_key='word_salad',
        share_adapter_key='salad',
        statistics_adapter_key='salad',
        results_adapter_key='salad',
        projection_adapter_key='salad_state',
        completion_adapter_key='standard',
        recheck_adapter_key='word_salad',
        difficulty_adapter_key='salad',
        channel_post_key='salad',
    ),
    DailyGameDefinition(
        game_id=CENSORLY_SCHEDULE.game_id,
        task_type='censorly',
        title='Цензурка',
        title_en='Censorly',
        short_title='Цензурка',
        pager_label='цензурками',
        schedule=CENSORLY_SCHEDULE,
        capabilities=DailyGameCapabilities(
            share_card=False,
            statistics=True,
            aggregate_results=True,
        ),
        statistics_adapter_key='censorly',
        results_adapter_key='censorly',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        difficulty_adapter_key='censorly',
        difficulty_solo_refresh=True,
        leaderboard_metric='attempts',
        heavy_payload=True,
        channel_post_key='censorly',
        archive_shows_answers=True,
    ),
    DailyGameDefinition(
        game_id=CRYPTIC_SCHEDULE.game_id,
        task_type=None,
        mechanics=MECHANICS_SINGLE_ANSWER,
        title='Криптик',
        short_title='Криптик',
        edition_title='Криптик',
        pager_label='криптиками',
        bulb_hints_key='cryptic',
        schedule=CRYPTIC_SCHEDULE,
        capabilities=DailyGameCapabilities(release_reset=False),
        statistics_adapter_key='cryptic',
        results_adapter_key='cryptic',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        difficulty_adapter_key='cryptic',
        channel_post_key='cryptic',
        archive_shows_answers=True,
    ),
    DailyGameDefinition(
        game_id=ALPHABETTY_SCHEDULE.game_id,
        task_type='alphabetty',
        title='Алфавитка',
        title_en='Alphabetty',
        short_title='Алфавитка',
        pager_label='алфавитками',
        schedule=ALPHABETTY_SCHEDULE,
        capabilities=DailyGameCapabilities(share_card=False, timer_starts_with_first_word=True),
        statistics_adapter_key='alphabet',
        results_adapter_key='alphabetty',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        difficulty_adapter_key='alphabetty',
        leaderboard_metric='attempts',
        archive_shows_answers=True,
    ),
    DailyGameDefinition(
        game_id=POROSHKI_SCHEDULE.game_id,
        task_type=None,
        mechanics=MECHANICS_SINGLE_ANSWER,
        title='Порошок',
        title_en='Poroshok',
        short_title='Порошок',
        edition_title='Порошок',
        pager_label='порошками',
        schedule=POROSHKI_SCHEDULE,
        capabilities=DailyGameCapabilities(release_reset=False),
        # The 4th line under the three: games.daily.catalog.poroshki.prepare_board.
        board_adapter_key='poroshki',
        bulb_hints_key='poroshki',
        statistics_guesses_title='Как ещё заканчивали',
        answer_suggestions=True,
        statistics_adapter_key='cryptic',
        results_adapter_key='cryptic',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        difficulty_adapter_key='cryptic',
        channel_post_key='poroshki',
        archive_shows_answers=True,
    ),
    DailyGameDefinition(
        game_id=ADVENT_SCHEDULE.game_id,
        task_type=None,
        mechanics=MECHANICS_SINGLE_ANSWER,
        title='New Year Hunt',
        title_en='New Year Hunt',
        short_title='New Year Hunt',
        pager_label='заданиями',
        schedule=ADVENT_SCHEDULE,
        capabilities=DailyGameCapabilities(aggregate_results=False, release_reset=False),
        statistics_adapter_key='cryptic',
        projection_adapter_key='attempts_info',
        completion_adapter_key='standard',
        recheck_adapter_key='chain',
        # Rated like a cryptic (one answer, hints, give-up), against its own norm.
        difficulty_adapter_key='cryptic',
        channel_post_key='advent',
        archive_shows_answers=True,
    ),
))


def daily_game_ids() -> frozenset[str]:
    """Ids of every registered daily game."""
    return frozenset(definition.game_id for definition in DAILY_GAME_REGISTRY.all())


def single_answer_game_ids() -> frozenset[str]:
    """Daily games of one ordinary task with one answer (адвент, Криптики…)."""
    return frozenset(definition.game_id for definition in DAILY_GAME_REGISTRY.single_answer())


def get_daily_game(game_id: str | None) -> DailyGameDefinition | None:
    """Return the registered definition without changing existing callers."""
    return DAILY_GAME_REGISTRY.get(game_id)


def daily_leaderboard_sort(game_id, requested) -> str:
    """Sort key for a daily aggregate table.

    Games that rank by attempts accept ``attempts`` or ``time``. Every other
    game stays on time, which is what the request asked for only when the
    game offers that choice.
    """
    definition = get_daily_game(game_id)
    if definition is None or definition.leaderboard_metric != 'attempts':
        return 'time'
    return requested if requested in ('attempts', 'time') else 'attempts'


def daily_game_counts_attempts(game_id) -> bool:
    definition = get_daily_game(game_id)
    return bool(definition and definition.leaderboard_metric == 'attempts')


def daily_game_has_heavy_payload(game_id) -> bool:
    definition = get_daily_game(game_id)
    return bool(definition and definition.heavy_payload)
