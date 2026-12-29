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
from games.puzzles.censorly.play import (
    apply_guess,
    apply_hint,
    apply_posted_hint,
    default_state,
    dump_state,
    load_state,
)
from games.tests.test_censorly import _make_puzzle_task


class CensorlyAttemptStepPlayTests(TestCase):
    def test_title_letters_open_in_order_cost_double_and_fold_from_steps(self):
        game, task, _share_hash, _puzzle = _make_puzzle_task()
        task.points = 20
        task.save()
        user = User.objects.create_user('cz_letters')

        def letter(number):
            return apply_posted_hint({'title_letter': number}, game=game, task=task, user=user)

        def title(result):
            return next(tok for tok in result['title_tokens'] if tok['kind'] == 'content')

        first = letter(1)
        self.assertEqual((first['status'], first['points'], first['hints']), ('hint', 18, 1))
        self.assertEqual(title(first)['opened_letters'], 'М')
        # A repeated request opens nothing and still shows the letter.
        again = letter(1)
        self.assertEqual((again['status'], again['points']), ('already_open', 18))
        self.assertEqual(again['newly_revealed'], [title(first)['id']])
        # The article text never shows the letters.
        self.assertFalse([tok for tok in first['body_tokens'] if tok.get('opened_letters')])

        number, last = 2, first
        while last['can_open_title_letter']:
            last = letter(number)
            self.assertEqual(last['status'], 'hint')
            number += 1
        token = title(last)
        shown = len(token['opened_letters']) + len(token.get('ending') or '')
        self.assertEqual(token['length'] - shown, 1)
        self.assertEqual(letter(number)['status'], 'error')

        won = apply_guess(game=game, task=task, word='Москва', user=user)
        self.assertEqual(won['status'], 'won')
        self.assertEqual(won['points'], 20 - 2 * (number - 1))
        attempts = list(Attempt.manager.filter(task=task, user=user).order_by('time', 'id'))
        self.assertEqual(float(attempts[-1].points), won['points'])
        self.assertTrue(all(row.text.startswith('#hint:') for row in attempts[:-1]))
        chain = load_state(ChainTaskState.objects.get(task=task, user=user).state)
        self.assertEqual(fold_states(row.state for row in attempts), chain)
        self.assertEqual(states_after(row.state for row in attempts)[-1], chain)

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

    def test_fold_matches_applying_attempts_one_by_one(self):
        import functools

        states = [
            self._state([{'word': 'кот', 'lemma': 'кот', 'hits': 1}], ['кот'], last_lemma='кот'),
            self._state(
                [{'word': 'кот', 'lemma': 'кот', 'hits': 1}, {'word': 'псы', 'lemma': 'пес', 'hits': 2}],
                ['кот', 'пес'], last_lemma='пес',
            ),
            self._state(
                [{'word': 'кот', 'lemma': 'кот', 'hits': 1}, {'word': 'псы', 'lemma': 'пес', 'hits': 2}],
                ['дом', 'кот', 'пес'], hinted_lemmas=['дом'], hints_taken=1, last_lemma='дом',
            ),
        ]
        steps = [dump_step(default_state(), states[0])] + [
            dump_step(before, after) for before, after in zip(states, states[1:])
        ]
        histories = [
            steps,
            [dump_state(states[1])] + steps[2:],          # a snapshot, then steps
            steps[:2] + ['', '{not json'] + steps[2:],    # unreadable rows in between
            steps + [dump_state(states[0])],              # a snapshot last
        ]
        for raws in histories:
            with self.subTest(raws=raws):
                expected = functools.reduce(apply_attempt, raws, default_state())
                self.assertEqual(fold_states(raws), expected)
        self.assertEqual(fold_states(steps), states[2])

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


class CompactCensorlyAttemptStatesTests(TestCase):
    def _legacy_game(self, username):
        game, task, _share_hash, _puzzle = _make_puzzle_task()
        user = User.objects.create_user(username)
        for word in ('столица', 'собака', 'Москва'):
            apply_guess(game=game, task=task, word=word, user=user)
        attempts = list(Attempt.manager.filter(task=task, user=user).order_by('time', 'id'))
        # Attempts before 2026-11 stored the whole state after their move.
        for attempt, state in zip(attempts, states_after(a.state for a in attempts)):
            Attempt.manager.filter(pk=attempt.pk).update(state=dump_state(state))
        return task, user

    def _states(self, task, user):
        return list(Attempt.manager.filter(task=task, user=user).order_by('time', 'id')
                    .values_list('state', flat=True))

    def test_snapshots_become_steps_that_fold_the_same_and_restore(self):
        import tempfile
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        task, user = self._legacy_game('cz_compact')
        legacy = self._states(task, user)
        self.assertFalse(any(is_step(raw) for raw in legacy))

        out = StringIO()
        call_command('compact_censorly_attempt_states', '--task', str(task.pk), stdout=out)
        self.assertIn('dry run: 3 row(s)', out.getvalue())
        self.assertEqual(self._states(task, user), legacy)

        with tempfile.TemporaryDirectory() as directory:
            out = StringIO()
            call_command('compact_censorly_attempt_states', '--task', str(task.pk), '--apply',
                         '--archive-dir', directory, stdout=out)
            compacted = self._states(task, user)
            self.assertTrue(all(is_step(raw) for raw in compacted))
            self.assertEqual(states_after(compacted), states_after(legacy))
            self.assertEqual(
                fold_states(compacted),
                load_state(ChainTaskState.objects.get(task=task, user=user).state),
            )

            archive = next(Path(directory).iterdir())
            call_command('compact_censorly_attempt_states', '--restore', str(archive), stdout=StringIO())
        self.assertEqual(self._states(task, user), legacy)

    def test_a_history_a_step_cannot_express_keeps_its_snapshots(self):
        from io import StringIO

        from django.core.management import call_command

        task, user = self._legacy_game('cz_compact_reset')
        attempts = list(Attempt.manager.filter(task=task, user=user).order_by('time', 'id'))
        # A reset: the last snapshot no longer holds the earlier guesses.
        Attempt.manager.filter(pk=attempts[-1].pk).update(state=dump_state(default_state()))
        legacy = self._states(task, user)

        out = StringIO()
        call_command('compact_censorly_attempt_states', '--task', str(task.pk), '--apply',
                     '--archive-dir', self._tmp(), stdout=out)

        self.assertIn('kept 1 history(ies)', out.getvalue())
        self.assertEqual(self._states(task, user), legacy)

    def _tmp(self):
        import shutil
        import tempfile

        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        return directory
