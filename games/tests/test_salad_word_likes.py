"""Лайки и дизлайки ответов салатика."""
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client, TestCase

from games.console.games.salad import create_word_salad, get_word_salad_detail
from games.models import ChainTaskState, Game, GameTaskGroup, Like, SaladWordLike, Task
from games.ops.analytics.identity import attach_anon_cookie
from games.puzzles.salad.rules import default_state, dump_state, load_state
from games.puzzles.salad.word_likes import (
    attach_word_reactions,
    merge_user_word_likes,
    word_reactions_meta,
)
from games.tests.test_salad_find_suggestions import GRID, _reference_rows, _set_lists
from games.tests.test_word_salad_daily import WordSaladSectionTests

WORDS = ['BCDE', 'FGHI', 'JKLM', 'NOPQ']
ANON = 'salad-word-like-anon'


class SaladWordLikeTests(TestCase):
    def setUp(self):
        _reference_rows()
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        self.link_id = detail['link_id']
        # Published long ago: the reaction view hides unpublished salads.
        GameTaskGroup.objects.filter(pk=self.link_id).update(number=1)
        self.task = _set_lists(Task.objects.get(pk=detail['task_id']), words=WORDS, rare=['FGH'])
        self.game = Game.objects.get(pk='salad')
        self.client = Client()
        attach_anon_cookie(self.client, ANON)

    def _solve(self, *indices, anon_key=ANON, **kwargs):
        state = default_state(len(GRID))
        state['solved_indices'] = list(indices)
        return ChainTaskState.objects.create(
            task=self.task, game=self.game, game_mode='general', anon_key=anon_key,
            state=dump_state(state), **kwargs,
        )

    def _react(self, word, likes=0, dislikes=0, client=None, anon_key=ANON):
        return (client or self.client).post(
            '/like-dislike/{}/word/'.format(self.task.id),
            {'word': word, 'likes': likes, 'dislikes': dislikes, 'game_id': 'salad', 'anon_key': anon_key},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_like_switch_and_remove(self):
        self._solve(1)
        self.assertEqual(
            self._react('fghi', likes=1).json(),
            {'likes': 1, 'dislikes': 0, 'liked': True, 'disliked': False},
        )
        self._react('FGHI', likes=1)
        row = SaladWordLike.objects.get()
        self.assertEqual((row.word, row.anon_key, row.value), ('FGHI', ANON, 1))
        self.assertEqual(
            self._react('FGHI', dislikes=1).json(),
            {'likes': 0, 'dislikes': 1, 'liked': False, 'disliked': True},
        )
        self._react('FGHI', dislikes=-1)
        self.assertFalse(SaladWordLike.objects.exists())
        self.assertFalse(Like.manager.exists())

    def test_vote_needs_the_word_solved_by_this_actor(self):
        self._solve(1, anon_key='somebody-else')
        self.assertEqual(self._react('FGHI', likes=1).status_code, 409)
        self._solve(0)
        self.assertEqual(self._react('FGHI', likes=1).status_code, 409)
        self.assertEqual(self._react('BCDE', likes=1).status_code, 200)
        self.assertEqual(SaladWordLike.objects.count(), 1)

    def test_taking_a_reaction_back_is_always_allowed(self):
        SaladWordLike.objects.create(task=self.task, word='JKLM', anon_key=ANON, value=1)
        self.assertEqual(self._react('JKLM', likes=-1).status_code, 200)
        self.assertFalse(SaladWordLike.objects.exists())

    def test_only_answers_and_valid_payloads(self):
        self._solve(0, 1, 2, 3)
        self.assertEqual(self._react('FGH', likes=1).status_code, 404)
        self.assertEqual(self._react('', likes=1).status_code, 404)
        self.assertEqual(self._react('FGHI', likes=1, dislikes=1).status_code, 400)

    def test_votes_follow_the_word_when_answers_are_reordered(self):
        row = self._solve(1)
        self._react('FGHI', likes=1)
        self.task.checker_data = json.dumps({'grid': GRID, 'words': ['FGHI', 'JKLM', 'NOPQ', 'BCDE']})
        with patch('games.realtime.track_compat.track_task_change'):
            self.task.save()
        row.refresh_from_db()
        self.assertEqual(load_state(row.state, len(GRID))['solved_indices'], [0])
        self.assertEqual(self._react('FGHI', dislikes=1).json()['dislikes'], 1)
        self.assertEqual(self._react('BCDE', likes=1).status_code, 409)

    def test_board_reactions_are_one_query(self):
        SaladWordLike.objects.create(task=self.task, word='FGHI', anon_key=ANON, value=-1)
        SaladWordLike.objects.create(task=self.task, word='FGHI', anon_key='other', value=1)
        ui = {'words': [
            {'normalized': 'FGHI', 'is_solved': True}, {'normalized': 'JKLM', 'is_solved': False},
        ]}
        with self.assertNumQueries(1):
            attach_word_reactions(ui, self.task, anon_key=ANON)
        self.assertEqual(
            ui['words'][0]['reaction'], {'likes': 1, 'dislikes': 1, 'liked': False, 'disliked': True},
        )
        self.assertFalse(word_reactions_meta(self.task)['FGHI']['disliked'])

    def test_page_has_buttons_only_for_solved_words(self):
        WordSaladSectionTests._ensure_login_modal_deps(self)
        self._solve(1)
        SaladWordLike.objects.create(task=self.task, word='FGHI', anon_key=ANON, value=1)
        SaladWordLike.objects.create(task=self.task, word='NOPQ', anon_key='other', value=-1)
        html = self.client.get('/salad/1/').content.decode()
        self.assertEqual(html.count('data-word-vote-side='), 2)
        self.assertEqual(html.count('new-word-vote--locked'), 3)
        self.assertEqual(html.count('new-word-vote--locked is-empty'), 2)
        # The votes start hidden until the salad is solved.
        self.assertEqual(html.count('data-hide-word-votes-toggle aria-pressed="true"'), 1)

    def test_locked_vote_has_no_buttons(self):
        html = render_to_string('task-content/salad/word_vote.html', {'word': {
            'is_solved': False, 'reaction': {'likes': 2, 'dislikes': 0, 'liked': False, 'disliked': False},
        }})
        self.assertNotIn('<button', html)
        self.assertIn('aria-label="Лайков: 2"', html)

    def test_console_shows_votes_and_removed_words(self):
        SaladWordLike.objects.create(task=self.task, word='NOPQ', anon_key='a', value=-1)
        SaladWordLike.objects.create(task=self.task, word='BCDE', anon_key='a', value=1)
        SaladWordLike.objects.create(task=self.task, word='OLD', anon_key='a', value=-1)
        self.assertEqual(get_word_salad_detail(self.link_id)['word_votes'], [
            {'word': 'BCDE', 'likes': 1, 'dislikes': 0, 'removed': False},
            {'word': 'NOPQ', 'likes': 0, 'dislikes': 1, 'removed': False},
            {'word': 'OLD', 'likes': 0, 'dislikes': 1, 'removed': True},
        ])

    def _mine(self, user):
        return dict(SaladWordLike.objects.filter(user=user).values_list('word', 'value'))

    def test_guest_votes_move_to_the_account(self):
        from games.identity.merge.anon_steps import anon_migration_counts, migrate_anon_history_step

        user = User.objects.create_user('salad-word-liker')
        for word in WORDS[:3]:
            SaladWordLike.objects.create(task=self.task, word=word, anon_key='g1', value=1)
        SaladWordLike.objects.create(task=self.task, word='FGHI', user=user, value=-1)
        self.assertEqual(anon_migration_counts('g1')['salad_word_likes'], 3)
        self.assertFalse(migrate_anon_history_step(user, 'g1', 'likes', batch_size=2)['complete'])
        self.assertTrue(migrate_anon_history_step(user, 'g1', 'likes', batch_size=2)['complete'])
        # The reaction made while logged in wins over the guest one.
        self.assertEqual(self._mine(user), {'BCDE': 1, 'FGHI': -1, 'JKLM': 1})
        self.assertFalse(SaladWordLike.objects.filter(anon_key='g1').exists())

    def test_account_merge(self):
        target = User.objects.create_user('salad-word-target')
        source = User.objects.create_user('salad-word-source')
        SaladWordLike.objects.create(task=self.task, word='BCDE', user=source, value=1)
        SaladWordLike.objects.create(task=self.task, word='FGHI', user=source, value=1)
        SaladWordLike.objects.create(task=self.task, word='FGHI', user=target, value=-1)
        self.assertEqual(merge_user_word_likes(target, source), 2)
        self.assertEqual(self._mine(target), {'BCDE': 1, 'FGHI': -1})
        self.assertFalse(SaladWordLike.objects.filter(user=source).exists())
