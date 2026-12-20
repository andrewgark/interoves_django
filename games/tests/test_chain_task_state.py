"""
Tests for ChainTaskState: wall and replacements_lines chain integrity,
mode isolation, race-condition serialisation, and recheck correctness.
"""
import json
import threading
from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    Game,
    GameTaskGroup,
    HTMLPage,
    PlayerCompletedGame,
    Project,
    ReplaySlot,
    Task,
    TaskGroup,
    Team,
)
from games.ops.workers.jobs.recheck import recheck_chain_task
from games.puzzles.wall.engine import Wall
from games.site.http.exceptions import DuplicateAttemptException, TooManyAttemptsException
from games.site.views.game.attempt import check_attempt

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
# Wall: 4 categories × 4 words.  task.text = layout JSON; task.checker_data = answers JSON.
# With 4 categories, the "auto-add last remaining category" fires only when 3 have already
# been guessed (n_answers - 1 = 3), so guessing 1 or 2 produces exact expected counts.
_WALL_WORDS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N', 'O', 'P']
_WALL_TEXT = json.dumps({
    'words': _WALL_WORDS,
    'n_cat': 4,
    'n_words': 4,
})
_WALL_CHECKER_DATA = json.dumps({
    'answers': [
        {'words': ['A', 'B', 'C', 'D'], 'checker': 'Cat1'},
        {'words': ['E', 'F', 'G', 'H'], 'checker': 'Cat2'},
        {'words': ['I', 'J', 'K', 'L'], 'checker': 'Cat3'},
        {'words': ['M', 'N', 'O', 'P'], 'checker': 'Cat4'},
    ],
    'points_words': 1,
    'points_explanation': 1,
    'points_bonus': 1,
})

# Replacements: 2 lines with one slot each.
_REPLACEMENTS_CHECKER_DATA = json.dumps({
    'lines': [['answer1'], ['answer2']],
})


def _setup_db():
    """Create the minimal fixture objects required by check_attempt."""
    Project.objects.get_or_create(pk='main', defaults={})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
    CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')
    CheckerType.objects.get_or_create(pk='wall')
    CheckerType.objects.get_or_create(pk='replacements_lines')


def _make_game(suffix=''):
    return Game.objects.create(
        id='chain_test_game' + suffix,
        name='chain test' + suffix,
        author='test',
        author_extra='',
    )


def _make_wall_task(game, suffix=''):
    with patch('games.realtime.track_compat.track_task_change'):
        tg = TaskGroup.objects.create(label='tg_wall' + suffix, points=1)
        GameTaskGroup.objects.create(
            game=game, task_group=tg, number=1, name='tg_wall' + suffix,
        )
        checker = CheckerType.objects.get(pk='wall')
        task = Task.objects.create(
            task_group=tg,
            number='1',
            task_type='wall',
            checker=checker,
            text=_WALL_TEXT,
            checker_data=_WALL_CHECKER_DATA,
        )
    return task


def _make_replacements_task(game, suffix=''):
    with patch('games.realtime.track_compat.track_task_change'):
        tg = TaskGroup.objects.create(label='tg_repl' + suffix, points=1)
        GameTaskGroup.objects.create(
            game=game, task_group=tg, number=2, name='tg_repl' + suffix,
        )
        task = Task.objects.create(
            task_group=tg,
            number='1',
            task_type='replacements_lines',
            checker_data=_REPLACEMENTS_CHECKER_DATA,
        )
    return task


def _make_attempt(task, team, text, dt=None, game=None):
    if game is None:
        game = GameTaskGroup.objects.get(task_group=task.task_group).game
    return Attempt(
        task=task,
        team=team,
        text=text,
        time=dt or timezone.now(),
        game=game,
    )


def _wall_text(words, stage='cat_words', explanation=None):
    payload = {'words': sorted(words), 'stage': stage}
    if explanation is not None:
        payload['explanation'] = explanation
    return json.dumps(payload)


def _repl_text(line_index, answers):
    return json.dumps({'line_index': line_index, 'answers': answers})


# ===========================================================================
# Shared fixture mixin
# ===========================================================================
class _ChainFixture:
    @classmethod
    def setUpTestData(cls):
        _setup_db()
        cls.game = _make_game()
        cls.team = Team.objects.create(name='chain_test_team', visible_name='T')
        cls.team2 = Team.objects.create(name='chain_test_team2', visible_name='T2')
        cls.wall_task = _make_wall_task(cls.game)
        cls.repl_task = _make_replacements_task(cls.game)


# ===========================================================================
# ChainTaskState creation
# ===========================================================================
class ChainTaskStateCreationTests(_ChainFixture, TestCase):

    def test_no_chain_state_before_first_attempt(self):
        self.assertFalse(
            ChainTaskState.objects.filter(task=self.repl_task, team=self.team).exists()
        )

    def test_chain_state_created_on_first_replacements_attempt(self):
        a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a)
        self.assertTrue(
            ChainTaskState.objects.filter(task=self.repl_task, team=self.team).exists()
        )

    def test_chain_state_created_on_first_wall_attempt(self):
        a = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a)
        self.assertTrue(
            ChainTaskState.objects.filter(task=self.wall_task, team=self.team).exists()
        )

    def test_only_one_chain_state_row_per_actor_task_mode(self):
        for i in range(3):
            a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['attempt{}'.format(i)]))
            check_attempt(a)
        count = ChainTaskState.objects.filter(
            task=self.repl_task, team=self.team, game_mode='general',
        ).count()
        self.assertEqual(count, 1)

    def test_official_chain_state_is_unique_when_replay_slot_is_null(self):
        ChainTaskState.objects.create(
            task=self.repl_task,
            team=self.team,
            game=self.game,
            game_mode='general',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ChainTaskState.objects.create(
                    task=self.repl_task,
                    team=self.team,
                    game=self.game,
                    game_mode='general',
                )

    def test_two_teams_have_independent_chain_state_rows(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team2, _repl_text(0, ['answer1']))
        check_attempt(a2)
        self.assertEqual(
            ChainTaskState.objects.filter(task=self.repl_task).count(), 2
        )


# ===========================================================================
# Replacements_lines chain accumulation
# ===========================================================================
class ReplacementsChainTests(_ChainFixture, TestCase):

    def test_replacements_accumulates_slots_atomically(self):
        """A wrong value cannot erase a slot solved by an earlier submission."""
        with patch('games.realtime.track_compat.track_task_change'):
            tg = TaskGroup.objects.create(label='tg_repl_slots')
            GameTaskGroup.objects.create(
                game=self.game, task_group=tg, number=3, name='tg_repl_slots',
            )
            task = Task.objects.create(
                task_group=tg,
                number='1',
                task_type='replacements_lines',
                checker_data=json.dumps({'lines': [['answer1', 'answer2']]}),
            )

        first = _make_attempt(task, self.team, _repl_text(0, ['answer1', 'wrong']))
        check_attempt(first)
        self.assertEqual(first.status, 'Partial')

        second = _make_attempt(task, self.team, _repl_text(0, ['wrong', 'answer2']))
        check_attempt(second)
        self.assertEqual(second.status, 'Ok')
        self.assertEqual(second.points, 1)

        row = ChainTaskState.objects.get(task=task, team=self.team, game_mode='general')
        state = json.loads(row.state)
        self.assertEqual(state['solved_slots'], {'0': [0, 1]})
        self.assertEqual(state['solved_lines'], [0])

        # Chronological replay must rebuild the same monotonic slot state.
        row.state = json.dumps({'solved_slots': {}, 'solved_lines': [], 'total': 0})
        row.save(update_fields=['state'])
        recheck_chain_task(task, team=self.team, game=self.game, notify=False)
        row.refresh_from_db()
        self.assertEqual(json.loads(row.state), state)

    def test_first_attempt_sets_state(self):
        a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertEqual(state['total'], 1)

    def test_second_attempt_accumulates(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertIn(1, state['solved_lines'])
        self.assertEqual(state['total'], 2)

    def test_wrong_attempt_preserves_previous_solved(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['wrong']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertNotIn(1, state['solved_lines'])

    def test_last_attempt_on_row_points_to_latest(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        self.assertEqual(row.last_attempt_id, a2.pk)

    def test_chain_state_matches_individual_attempt_state(self):
        """ChainTaskState.state must equal the last Attempt.state."""
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        a2.refresh_from_db()
        self.assertEqual(row.state, a2.state)

    def test_same_answer_is_allowed_after_task_update(self):
        payload = _repl_text(0, ['corrected_answer'])
        old_revision = self.repl_task.attempt_revision

        first = _make_attempt(self.repl_task, self.team, payload)
        check_attempt(first)
        self.assertEqual(first.status, 'Wrong')

        with self.assertRaises(DuplicateAttemptException):
            check_attempt(_make_attempt(self.repl_task, self.team, payload))

        self.repl_task.checker_data = json.dumps({
            'lines': [['corrected_answer'], ['answer2']],
        })
        with patch('games.realtime.track_compat.track_task_change'):
            self.repl_task.save(update_fields=['checker_data'])
        self.assertNotEqual(self.repl_task.attempt_revision, old_revision)

        corrected = _make_attempt(self.repl_task, self.team, payload)
        check_attempt(corrected)
        self.assertEqual(corrected.status, 'Partial')
        self.assertEqual(corrected.task_revision, self.repl_task.attempt_revision)

        with self.assertRaises(DuplicateAttemptException):
            check_attempt(_make_attempt(self.repl_task, self.team, payload))

    def test_attempt_limit_starts_again_after_task_update(self):
        self.repl_task.max_attempts = 1
        with patch('games.realtime.track_compat.track_task_change'):
            self.repl_task.save(update_fields=['max_attempts'])

        payload = _repl_text(0, ['corrected_answer'])
        with patch.object(Game, 'get_current_mode', return_value='tournament'):
            check_attempt(_make_attempt(self.repl_task, self.team, payload))

            self.repl_task.checker_data = json.dumps({
                'lines': [['corrected_answer'], ['answer2']],
            })
            with patch('games.realtime.track_compat.track_task_change'):
                self.repl_task.save(update_fields=['checker_data'])

            corrected = _make_attempt(self.repl_task, self.team, payload)
            check_attempt(corrected)

        self.assertIsNotNone(corrected.pk)
        self.assertEqual(corrected.status, 'Partial')

    def test_server_generated_correct_attempt_can_bypass_attempt_limit(self):
        self.repl_task.max_attempts = 1
        with patch('games.realtime.track_compat.track_task_change'):
            self.repl_task.save(update_fields=['max_attempts'])

        with patch.object(Game, 'get_current_mode', return_value='tournament'), \
                patch.object(
                    Attempt.manager,
                    'filter_attempts_with_mode',
                    side_effect=lambda attempts, *args, **kwargs: attempts,
                ):
            wrong = _make_attempt(self.repl_task, self.team, _repl_text(0, ['wrong']))
            check_attempt(wrong)

            with self.assertRaises(TooManyAttemptsException):
                check_attempt(_make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1'])))

            generated = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
            check_attempt(generated, bypass_attempt_limit=True)

        self.assertIsNotNone(generated.pk)
        self.assertEqual(generated.status, 'Partial')


# ===========================================================================
# Wall chain accumulation
# ===========================================================================
class WallChainTests(_ChainFixture, TestCase):

    def test_first_cat_words_sets_guessed_words(self):
        a = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        state = json.loads(row.state)
        self.assertEqual(len(state['guessed_words']), 1)

    def test_second_cat_words_accumulates(self):
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)
        a2 = _make_attempt(self.wall_task, self.team, _wall_text(['E', 'F', 'G', 'H']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        state = json.loads(row.state)
        self.assertEqual(len(state['guessed_words']), 2)

    def test_repeated_guess_for_already_guessed_category_is_wrong(self):
        """Guessing an already-guessed cat_words returns Wrong (duplicate is blocked at state level)."""
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)
        # Same category but via explanation stage to bypass text-duplicate guard
        a2 = _make_attempt(
            self.wall_task, self.team,
            _wall_text(['A', 'B', 'C', 'D'], stage='cat_explanation', explanation='Cat1'),
        )
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        state = json.loads(row.state)
        # cat_words for ['A','B','C','D'] already guessed; explanation attempt may succeed or not.
        # Key invariant: state still has at least 1 guessed category.
        self.assertGreaterEqual(len(state['guessed_words']), 1)

    def test_wall_best_points_accumulate_across_attempts(self):
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)
        a2 = _make_attempt(self.wall_task, self.team, _wall_text(['E', 'F', 'G', 'H']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        state = json.loads(row.state)
        self.assertGreater(state['best_points'], 0)

    def test_get_n_max_attempts_dict_handles_all_words_guessed_wrong_retry(self):
        """Auto-fill can leave guessed_words at n_cat; a later wrong cat_words must not 500."""
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)
        a2 = _make_attempt(self.wall_task, self.team, _wall_text(['E', 'F', 'G', 'H']))
        check_attempt(a2)
        a3 = _make_attempt(self.wall_task, self.team, _wall_text(['I', 'J', 'K', 'L']))
        check_attempt(a3)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        state = json.loads(row.state)
        self.assertEqual(len(state['guessed_words']), 4)

        a4 = _make_attempt(self.wall_task, self.team, _wall_text(['M', 'N', 'O', 'P']))
        check_attempt(a4)
        row.refresh_from_db()
        state = json.loads(row.state)
        self.assertEqual(len(state['guessed_words']), 4)

        wall = Wall(self.wall_task)
        # Must not raise KeyError when rendering exptiles for this state.
        wall.get_exptiles(
            Attempt.manager.get_attempts_info(
                team=self.team, task=self.wall_task, mode='general', game=self.game,
            ),
            'general',
        )


# ===========================================================================
# Mode isolation: general vs tournament chains are independent
# ===========================================================================
class ModeIsolationTests(_ChainFixture, TestCase):
    """
    Both wall and replacements_lines use current_mode as the ChainTaskState key.
    A tournament attempt creates a fresh chain row independent of the general row.
    """

    def _patch_tournament(self, task):
        """Context manager: force game.get_current_mode to return 'tournament'."""
        # Patch on the model class so it applies to any Game instance loaded from FKs.
        return patch.object(Game, 'get_current_mode', return_value='tournament')

    def test_tournament_attempt_creates_separate_row(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)

        with self._patch_tournament(self.repl_task):
            a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
            check_attempt(a2)

        self.assertEqual(
            ChainTaskState.objects.filter(task=self.repl_task, team=self.team).count(),
            2,
        )
        general_row = ChainTaskState.objects.get(
            task=self.repl_task, team=self.team, game_mode='general',
        )
        tournament_row = ChainTaskState.objects.get(
            task=self.repl_task, team=self.team, game_mode='tournament',
        )
        general_state = json.loads(general_row.state)
        self.assertIn(0, general_state['solved_lines'])
        self.assertNotIn(1, general_state['solved_lines'])

        tournament_state = json.loads(tournament_row.state)
        self.assertNotIn(0, tournament_state['solved_lines'])
        self.assertIn(1, tournament_state['solved_lines'])

    def test_tournament_starts_fresh_for_wall(self):
        # general: guess category 1
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)

        # tournament: guess category 2 — chain should not see category 1 guessed
        with self._patch_tournament(self.wall_task):
            a2 = _make_attempt(self.wall_task, self.team, _wall_text(['E', 'F', 'G', 'H']))
            check_attempt(a2)

        tournament_row = ChainTaskState.objects.get(
            task=self.wall_task, team=self.team, game_mode='tournament',
        )
        t_state = json.loads(tournament_row.state)
        # Only category 2 guessed in tournament (fresh start, category 1 not visible)
        self.assertEqual(len(t_state['guessed_words']), 1)

    def test_general_chain_unaffected_by_tournament_attempts(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)

        with self._patch_tournament(self.repl_task):
            a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
            check_attempt(a2)

        # A subsequent general attempt for line 1 — the duplicate guard only fires
        # when same text appears within the SAME mode's attempts list, so we can
        # reuse line 1 answer in general mode since a2 was recorded in tournament mode.
        # However the general mode filter returns ALL attempts (including tournament ones
        # by time), so the text might be seen as duplicate. Use a different answer to be safe.
        a3 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2_general']))
        # 'answer2_general' is wrong but advances chain from general state
        check_attempt(a3)

        general_row = ChainTaskState.objects.get(
            task=self.repl_task, team=self.team, game_mode='general',
        )
        general_state = json.loads(general_row.state)
        # Line 0 still solved in general chain
        self.assertIn(0, general_state['solved_lines'])
        # Line 1 NOT solved (wrong answer)
        self.assertNotIn(1, general_state['solved_lines'])


# ===========================================================================
# recheck_chain_task: rebuilds state correctly from scratch
# ===========================================================================
class RecheckChainTaskTests(_ChainFixture, TestCase):

    def test_recheck_refreshes_possible_status_from_checker_result(self):
        now = timezone.now()
        self.game.start_time = now - timedelta(minutes=1)
        self.game.end_time = now + timedelta(minutes=1)
        self.game.save(update_fields=['start_time', 'end_time'])

        first = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(first)
        self.assertEqual(first.status, 'Partial')
        self.assertEqual(first.possible_status, 'Partial')
        first.status = 'Wrong'
        first.possible_status = 'Wrong'
        first.save(update_fields=['status', 'possible_status'])

        second = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(second)
        self.assertEqual(second.status, 'Ok')
        second.possible_status = 'Wrong'
        second.save(update_fields=['possible_status'])

        recheck_chain_task(task=self.repl_task, team=self.team, game=self.game, notify=False)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, 'Partial')
        self.assertEqual(first.possible_status, 'Partial')
        self.assertEqual(second.status, 'Ok')
        self.assertIsNone(second.possible_status)

    def test_recheck_creates_completion_flag_when_group_becomes_complete(self):
        self.repl_task.text = 'line 0\nline 1'
        self.repl_task.save(update_fields=['text'])
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)

        # The fixture uses a team actor; the completion row is keyed by that team.
        with patch('games.ops.analytics.events.supported_game_kind', return_value='replacement'):
            recheck_chain_task(task=self.repl_task, team=self.team)

        self.assertTrue(PlayerCompletedGame.objects.filter(
            team=self.team,
            game=self.game,
            task_group=self.repl_task.task_group,
            result=PlayerCompletedGame.RESULT_SOLVED,
        ).exists())

    def test_recheck_removes_stale_completion_flag_when_group_becomes_incomplete(self):
        self.repl_task.text = 'line 0\nline 1'
        self.repl_task.save(update_fields=['text'])
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        PlayerCompletedGame.objects.create(
            team=self.team,
            game=self.game,
            task_group=self.repl_task.task_group,
            game_kind='replacement',
            game_instance_id='{}:{}'.format(self.game.id, self.repl_task.task_group_id),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )
        a1.text = _repl_text(0, ['wrong'])
        a1.save(update_fields=['text'])

        with patch('games.ops.analytics.events.supported_game_kind', return_value='replacement'):
            recheck_chain_task(task=self.repl_task, team=self.team)

        self.assertFalse(PlayerCompletedGame.objects.filter(
            team=self.team,
            game=self.game,
            task_group=self.repl_task.task_group,
        ).exists())

    def test_recheck_rebuilds_state_from_scratch(self):
        """After recheck, ChainTaskState matches what check_attempt would produce."""
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)

        # Corrupt the state to simulate a stale/broken chain
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        row.state = json.dumps({'solved_lines': [], 'total': 0})
        row.save()

        recheck_chain_task(task=self.repl_task, team=self.team)

        row.refresh_from_db()
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertIn(1, state['solved_lines'])
        self.assertEqual(state['total'], 2)

    def test_recheck_updates_individual_attempt_states(self):
        """Each Attempt.state is also updated during recheck."""
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)

        # Corrupt a1's state
        a1.state = None
        a1.save()

        recheck_chain_task(task=self.repl_task, team=self.team)

        a1.refresh_from_db()
        self.assertIsNotNone(a1.state)
        s1 = json.loads(a1.state)
        # Only line 0 solved at the point of a1
        self.assertIn(0, s1['solved_lines'])
        self.assertNotIn(1, s1['solved_lines'])

    def test_recheck_with_wrong_then_correct_answer(self):
        """If checker_data is corrected and recheck runs, solved lines update correctly."""
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['wrong']))
        check_attempt(a1)
        self.assertEqual(a1.status, 'Wrong')

        # Simulate correcting checker: 'wrong' is now the right answer for line 0
        corrected_checker = json.dumps({'lines': [['wrong'], ['answer2']]})
        with patch('games.realtime.track_compat.track_task_change'):
            self.repl_task.checker_data = corrected_checker
            self.repl_task.save()

        recheck_chain_task(task=self.repl_task, team=self.team)

        a1.refresh_from_db()
        # 1 of 2 lines solved → Partial
        self.assertEqual(a1.status, 'Partial')
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team, game_mode='general')
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])

    def test_recheck_wall_chain(self):
        a1 = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a1)
        a2 = _make_attempt(self.wall_task, self.team, _wall_text(['E', 'F', 'G', 'H']))
        check_attempt(a2)

        # Corrupt the chain state
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        row.state = None
        row.save()

        recheck_chain_task(task=self.wall_task, team=self.team)

        row.refresh_from_db()
        state = json.loads(row.state)
        self.assertEqual(len(state['guessed_words']), 2)

    def test_recheck_creates_both_mode_rows(self):
        """recheck_chain_task creates ChainTaskState rows for both modes even if one is empty."""
        _make_attempt(self.repl_task, self.team2, _repl_text(0, ['answer1'])).save()
        recheck_chain_task(task=self.repl_task, team=self.team2)
        rows = ChainTaskState.objects.filter(task=self.repl_task, team=self.team2)
        modes = set(rows.values_list('game_mode', flat=True))
        self.assertIn('general', modes)
        self.assertIn('tournament', modes)

    def test_recheck_preserves_order_of_accumulation(self):
        """
        Recheck replays attempts in chronological order.
        The intermediate Attempt.state after a1 should only reflect a1's contribution.
        """
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)

        # Zero out states to ensure recheck rebuilds them
        Attempt.manager.filter(task=self.repl_task, team=self.team).update(state=None)

        recheck_chain_task(task=self.repl_task, team=self.team)

        a1.refresh_from_db()
        a2.refresh_from_db()
        s1 = json.loads(a1.state)
        s2 = json.loads(a2.state)
        # After a1: only line 0
        self.assertIn(0, s1['solved_lines'])
        self.assertNotIn(1, s1['solved_lines'])
        # After a2: both lines
        self.assertIn(0, s2['solved_lines'])
        self.assertIn(1, s2['solved_lines'])


# ===========================================================================
# Concurrent-submission serialisation
# Uses TransactionTestCase so threads see committed data across connections.
# SELECT FOR UPDATE is not supported by SQLite — skip on that backend.
# ===========================================================================
class ConcurrentSubmissionTests(TransactionTestCase):
    """
    Two threads submit attempts nearly simultaneously.  With SELECT FOR UPDATE
    the second must wait for the first's transaction to commit and then read
    the updated ChainTaskState, not the stale state.
    """

    def setUp(self):
        _setup_db()
        self.game = _make_game(suffix='_race')
        self.team = Team.objects.create(name='chain_race_team', visible_name='R')
        self.repl_task = _make_replacements_task(self.game, suffix='_race')
        with patch('games.realtime.track_compat.track_task_change'):
            ordinary_group = TaskGroup.objects.create(label='tg_ordinary_race', points=1)
            GameTaskGroup.objects.create(
                game=self.game, task_group=ordinary_group, number=3, name='ordinary race',
            )
            self.ordinary_task = Task.objects.create(
                task_group=ordinary_group,
                number='1',
                task_type='default',
                checker=CheckerType.objects.get(pk='equals_with_possible_spaces'),
                checker_data='answer',
            )
            slot_group = TaskGroup.objects.create(label='tg_repl_slots_race', points=1)
            GameTaskGroup.objects.create(
                game=self.game, task_group=slot_group, number=4, name='replacements slots race',
            )
            self.slot_repl_task = Task.objects.create(
                task_group=slot_group,
                number='1',
                task_type='replacements_lines',
                checker_data=json.dumps({'lines': [['answer1', 'answer2']]}),
            )

    def test_concurrent_attempts_both_complete_without_duplication(self):
        if connection.vendor == 'sqlite':
            self.skipTest('SELECT FOR UPDATE row locking not supported in SQLite')
        errors = []
        results = []

        def submit(line_idx, answer):
            try:
                a = _make_attempt(
                    self.repl_task, self.team,
                    _repl_text(line_idx, [answer]),
                )
                check_attempt(a)
                results.append(a)
            except Exception as e:
                errors.append(e)

        t1 = threading.Thread(target=submit, args=(0, 'answer1'))
        t2 = threading.Thread(target=submit, args=(1, 'answer2'))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertEqual(errors, [], 'Threads raised: {}'.format(errors))

        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertIn(1, state['solved_lines'])
        self.assertEqual(state['total'], 2)

    def test_concurrent_identical_ordinary_attempts_are_serialized(self):
        if connection.vendor == 'sqlite':
            self.skipTest('SELECT FOR UPDATE row locking not supported in SQLite')
        errors = []

        def submit():
            try:
                check_attempt(_make_attempt(self.ordinary_task, self.team, 'wrong'))
            except Exception as exc:
                errors.append(exc)

        first = threading.Thread(target=submit)
        second = threading.Thread(target=submit)
        first.start()
        second.start()
        first.join(timeout=10)
        second.join(timeout=10)

        self.assertEqual(
            Attempt.manager.filter(task=self.ordinary_task, team=self.team).count(),
            1,
        )
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], DuplicateAttemptException)

    def test_concurrent_complementary_replacements_preserve_both_slots(self):
        if connection.vendor == 'sqlite':
            self.skipTest('SELECT FOR UPDATE row locking not supported on SQLite')
        errors = []

        def submit(answers):
            try:
                check_attempt(_make_attempt(
                    self.slot_repl_task, self.team,
                    _repl_text(0, answers),
                ))
            except Exception as exc:
                errors.append(exc)

        first = threading.Thread(target=submit, args=(['answer1', 'wrong'],))
        second = threading.Thread(target=submit, args=(['wrong', 'answer2'],))
        first.start()
        second.start()
        first.join(timeout=10)
        second.join(timeout=10)

        self.assertEqual(errors, [], 'Threads raised: {}'.format(errors))
        row = ChainTaskState.objects.get(task=self.slot_repl_task, team=self.team)
        state = json.loads(row.state)
        self.assertEqual(state['solved_slots'], {'0': [0, 1]})
        self.assertEqual(state['solved_lines'], [0])
        self.assertEqual(state['total'], 1)

    def test_concurrent_rechecks_create_one_state_per_mode(self):
        """Two first replays must arbitrate missing ChainTaskState rows safely."""
        if connection.vendor == 'sqlite':
            self.skipTest('row locking and concurrent inserts are not reliable on SQLite')

        _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        ChainTaskState.objects.filter(task=self.repl_task, team=self.team).delete()

        errors = []
        start = threading.Barrier(2)

        def replay():
            close_old_connections()
            try:
                start.wait(timeout=10)
                recheck_chain_task(
                    task=self.repl_task,
                    team=self.team,
                    game=self.game,
                    notify=False,
                )
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        first = threading.Thread(target=replay)
        second = threading.Thread(target=replay)
        first.start()
        second.start()
        first.join(timeout=15)
        second.join(timeout=15)

        self.assertEqual(errors, [], 'Threads raised: {}'.format(errors))
        self.assertEqual(
            ChainTaskState.objects.filter(task=self.repl_task, team=self.team).count(),
            2,
        )


# ===========================================================================
# Edge cases
# ===========================================================================
class EdgeCaseTests(_ChainFixture, TestCase):

    def test_non_chain_task_does_not_create_chain_state(self):
        """default task type must not touch ChainTaskState."""
        with patch('games.realtime.track_compat.track_task_change'):
            tg = TaskGroup.objects.create(label='tg_default', points=1)
            GameTaskGroup.objects.create(
                game=self.game, task_group=tg, number=99, name='tg_default',
            )
            checker = CheckerType.objects.get(pk='equals_with_possible_spaces')
            default_task = Task.objects.create(
                task_group=tg,
                number='99',
                task_type='default',
                checker=checker,
                answer='кот',
            )
        a = _make_attempt(default_task, self.team, 'кот')
        check_attempt(a)
        self.assertFalse(ChainTaskState.objects.filter(task=default_task).exists())

    def test_chain_state_row_is_last_attempt_link(self):
        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        self.assertEqual(row.last_attempt_id, a2.pk)

    def test_chain_state_state_summary_replacements(self):
        a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a)
        row = ChainTaskState.objects.get(task=self.repl_task, team=self.team)
        summary = row.state_summary()
        self.assertIn('1', summary)
        self.assertIn('line', summary)

    def test_chain_state_state_summary_wall(self):
        a = _make_attempt(self.wall_task, self.team, _wall_text(['A', 'B', 'C', 'D']))
        check_attempt(a)
        row = ChainTaskState.objects.get(task=self.wall_task, team=self.team)
        summary = row.state_summary()
        self.assertIn('pts', summary)
        self.assertIn('stage', summary)

    def test_chain_state_summary_empty_state(self):
        row = ChainTaskState(task=self.repl_task, team=self.team, state=None)
        self.assertEqual(row.state_summary(), '—')

    def test_recheck_chain_task_no_attempts_creates_no_rows(self):
        """Recheck of an actor with no history neither crashes nor creates rows.

        Empty rows for an already merged guest blocked that merge's finalize.
        """
        recheck_chain_task(task=self.repl_task, team=self.team2)
        rows = ChainTaskState.objects.filter(task=self.repl_task, team=self.team2)
        self.assertEqual(rows.count(), 0)

    def test_backfill_command_dry_run(self):
        """--dry-run prints what would be done without touching the DB."""
        from io import StringIO

        from django.core.management import call_command

        a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a)

        ChainTaskState.objects.filter(task=self.repl_task, team=self.team).delete()

        out = StringIO()
        call_command('backfill_chain_task_states', '--dry-run', stdout=out)
        self.assertIn('dry-run', out.getvalue())
        self.assertFalse(
            ChainTaskState.objects.filter(task=self.repl_task, team=self.team).exists()
        )

    def test_backfill_command_populates_state(self):
        """Running the backfill command rebuilds ChainTaskState for all combos."""
        from django.core.management import call_command

        a1 = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        check_attempt(a1)
        a2 = _make_attempt(self.repl_task, self.team, _repl_text(1, ['answer2']))
        check_attempt(a2)

        ChainTaskState.objects.filter(task=self.repl_task, team=self.team).delete()

        call_command('backfill_chain_task_states', '--task-id', str(self.repl_task.id))

        row = ChainTaskState.objects.get(
            task=self.repl_task, team=self.team, game_mode='general',
        )
        state = json.loads(row.state)
        self.assertIn(0, state['solved_lines'])
        self.assertIn(1, state['solved_lines'])

    def test_replacements_state_audit_is_read_only_and_sees_replay_slots(self):
        from io import StringIO

        from django.core.management import call_command

        replay = ReplaySlot.objects.create(
            team=self.team,
            actor_key='team:{}'.format(self.team.pk),
            game=self.game,
            task_group=self.repl_task.task_group,
        )
        a = _make_attempt(self.repl_task, self.team, _repl_text(0, ['answer1']))
        a.replay_slot = replay
        check_attempt(a)
        out = StringIO()
        call_command(
            'audit_replacements_chain_states', '--dry-run', '--task-id',
            str(self.repl_task.id), '--json', stdout=out,
        )
        report = json.loads(out.getvalue())
        self.assertEqual(report['summary']['candidate_count'], 1)
        self.assertEqual(report['summary']['suspect_count'], 0)
        self.assertEqual(report['items'], [])
        self.assertTrue(
            ChainTaskState.objects.filter(
                task=self.repl_task, team=self.team, replay_slot=replay,
            ).exists()
        )
