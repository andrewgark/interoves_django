"""Цензурка attempts store their move's step; folding them gives the state."""

from __future__ import annotations

import json

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from games.models import Attempt, ChainTaskState
from games.ops.analytics.events import is_task_completion_state
from games.puzzles.censorly.article.redact import title_opening_lemmas
from games.puzzles.censorly.attempt_state import (
    apply_attempt,
    dump_step,
    fold_states,
    is_step,
    states_after,
)
from games.puzzles.censorly.play import apply_guess, apply_hint, default_state, dump_state, load_state
from games.tests.test_censorly import _make_puzzle_task


class CensorlyAttemptStepPlayTests(TestCase):
    def test_played_attempts_store_steps_that_fold_into_the_chain_state(self):
        game, task, _share_hash, puzzle = _make_puzzle_task()
        user = User.objects.create_user('cz_step_player')
        title_lemmas = title_opening_lemmas(puzzle)
        hint_token = next(
            token for token in puzzle['body_tokens']
            if token.get('kind') == 'content'
            and token.get('lemma') not in title_lemmas | {'столица', 'собака'}
            and token.get('initially_open') is not True
        )

        self.assertEqual(apply_guess(game=game, task=task, word='столица', user=user)['status'], 'hit')
        self.assertEqual(apply_guess(game=game, task=task, word='собака', user=user)['status'], 'miss')
        self.assertEqual(
            apply_hint(game=game, task=task, token_id=hint_token['id'], user=user)['status'], 'hint',
        )
        apply_guess(game=game, task=task, word='Москва', user=user)

        attempts = list(Attempt.manager.filter(task=task, user=user).order_by('time', 'id'))
        self.assertEqual(len(attempts), 4)
        self.assertTrue(all(is_step(attempt.state) for attempt in attempts))
        # A step holds only its move, however long the game.
        self.assertTrue(all(len(attempt.state) < 300 for attempt in attempts))
        self.assertEqual(json.loads(attempts[2].state)['hints'], 1)

        chain = load_state(ChainTaskState.objects.get(task=task, user=user).state)
        folded = fold_states(attempt.state for attempt in attempts)
        self.assertEqual(folded, chain)
        self.assertTrue(folded['won'])
        self.assertEqual(folded['hints_taken'], 1)
        self.assertEqual([guess['word'] for guess in folded['guesses']], ['столица', 'собака', 'москва'])
        # Completion checks read ``won`` from the winning step itself.
        self.assertEqual(attempts[-1].status, 'Ok')
        self.assertTrue(is_task_completion_state(task, attempts[-1].state))
        self.assertFalse(is_task_completion_state(task, attempts[0].state))


class CensorlyAttemptStepFoldTests(SimpleTestCase):
    def _state(self, guesses, revealed, **extra):
        return load_state(json.dumps({
            'guesses': guesses, 'revealed_lemmas': revealed, **extra,
        }))

    def test_a_full_snapshot_replaces_the_running_state_and_steps_continue_it(self):
        legacy = self._state(
            [{'word': 'кот', 'lemma': 'кот', 'hits': 2}], ['кот'], last_lemma='кот',
        )
        after = self._state(
            [{'word': 'кот', 'lemma': 'кот', 'hits': 2}, {'word': 'псы', 'lemma': 'пес', 'hits': 1}],
            ['кот', 'пес'], last_lemma='пес',
        )
        raws = [dump_state(legacy), dump_step(legacy, after)]

        self.assertFalse(is_step(raws[0]))
        self.assertTrue(is_step(raws[1]))
        self.assertEqual(states_after(raws), [legacy, after])
        self.assertEqual(fold_states(raws), after)

    def test_unreadable_values_leave_the_state_as_it_was(self):
        state = self._state([{'word': 'кот', 'lemma': 'кот', 'hits': 1}], ['кот'])
        for raw in (None, '', '{not json', '[1, 2]'):
            with self.subTest(raw=raw):
                self.assertEqual(apply_attempt(state, raw), state)
        self.assertEqual(fold_states([]), default_state())

    def test_a_hint_step_adds_the_lemma_and_one_hint(self):
        before = self._state([], [])
        after = self._state([], ['кот'], hinted_lemmas=['кот'], hints_taken=1, last_lemma='кот')
        step = json.loads(dump_step(before, after))

        self.assertEqual(step['guesses'], [])
        self.assertEqual((step['opened'], step['hinted'], step['hints']), (['кот'], ['кот'], 1))
        self.assertEqual(apply_attempt(before, dump_step(before, after)), after)


class CensorlyRecheckOnStepsTests(TestCase):
    def test_recheck_replays_step_attempts_without_changes(self):
        from io import StringIO

        from django.core.management import call_command

        game, task, _share_hash, _puzzle = _make_puzzle_task()
        user = User.objects.create_user('cz_step_recheck')
        for word in ('столица', 'собака', 'люди'):
            apply_guess(game=game, task=task, word=word, user=user)

        out = StringIO()
        call_command('recheck_censorly_guesses', '--task', str(task.pk), '--lemma', 'столица', stdout=out)

        self.assertIn('0 actor(s) to change', out.getvalue())
