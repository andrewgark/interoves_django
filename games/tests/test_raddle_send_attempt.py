"""Интеграционные тесты POST /send_attempt/ для raddle — контракт JSON-ответа."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    DailySolveTiming,
    Game,
    GameTaskGroup,
    Hint,
    HintAttempt,
    HTMLPage,
    PlayerStartedGame,
    Project,
    Task,
    TaskGroup,
)
from games.ops.analytics.identity import attach_anon_cookie

MINI_LADDER = {
    'lengths': [3, 3, 3, 3],
    'hints': ['A ____', '____ C', '____ D'],
    'words': ['AAA', 'BBB', 'CCC', 'DDD'],
}

# Пять слов: сначала playable только 1 и 3; индекс 2 — «как КАНАВА» до раскрытия края.
LONG_LADDER = {
    'lengths': [3, 3, 3, 3, 3],
    'hints': ['A ____', '____ C', '____ D', '____ E'],
    'words': ['AAA', 'BBB', 'CCC', 'DDD', 'EEE'],
}


def _ensure_fixtures():
    Project.objects.get_or_create(pk='sections', defaults={})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
    CheckerType.objects.get_or_create(pk='raddle')


class RaddleSendAttemptTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_fixtures()
        now = timezone.now()
        with patch('games.realtime.track_compat.track_task_change'):
            cls.game = Game.objects.create(
                id='raddle_send_test',
                name='Raddle send',
                author='test',
                author_extra='',
                project_id='sections',
                is_ready=True,
                is_tournament=False,
                start_time=now - timedelta(days=1),
                end_time=now + timedelta(days=1),
            )
            cls.tg = TaskGroup.objects.create(label='raddle_send_tg')
            GameTaskGroup.objects.create(
                game=cls.game, task_group=cls.tg, number=1, name='L1',
            )
            cls.task = Task.objects.create(
                task_group=cls.tg,
                number='1',
                task_type='raddle',
                checker=CheckerType.objects.get(pk='raddle'),
                points=1,
                checker_data=json.dumps(MINI_LADDER, ensure_ascii=False),
                answer='AAA\nBBB\nCCC\nDDD',
            )
        cls.anon_key = 'raddle-send-anon'
        cls.post_url = '/send_attempt/{}/'.format(cls.task.id)

    def setUp(self):
        self.client = Client()
        attach_anon_cookie(self.client, self.anon_key)

    def _post_word(self, word_index, word):
        return self.client.post(
            self.post_url,
            {
                'game_id': self.game.id,
                'anon_key': self.anon_key,
                'word_index': word_index,
                'word': word,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_get_is_rejected_instead_of_returning_json(self):
        response = self.client.get(self.post_url)

        self.assertEqual(response.status_code, 405)

    def test_raddle_auxiliary_gets_are_rejected(self):
        for endpoint in ('send_raddle_ui', 'send_raddle_assist'):
            response = self.client.get('/{}/{}/'.format(endpoint, self.task.id))
            self.assertEqual(response.status_code, 405)

    def test_native_browser_form_post_redirects_back_to_game(self):
        response = self.client.post(
            self.post_url,
            {
                'game_id': self.game.id,
                'anon_key': self.anon_key,
                'word_index': 1,
                'word': 'BBB',
            },
            HTTP_ACCEPT='text/html,application/xhtml+xml',
            HTTP_REFERER='/ladder/1/',
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/ladder/1/')
        self.assertEqual(Attempt.manager.filter(task=self.task).count(), 1)

    def _post_assist(self, word_index, tier):
        return self.client.post(
            '/send_raddle_assist/{}/'.format(self.task.id),
            {
                'game_id': self.game.id,
                'anon_key': self.anon_key,
                'word_index': word_index,
                'tier': tier,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_correct_response_contract(self):
        resp = self._post_word(1, 'BBB')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertTrue(data['raddle_correct'])
        self.assertEqual(data['raddle_word_index'], 1)
        self.assertNotIn('raddle_needs_sync', data)
        self.assertIn('update_task_html_new', data)

    def _post_letter(self, word_index, letter):
        return self.client.post(
            '/send_raddle_assist/{}/'.format(self.task.id),
            {
                'game_id': self.game.id, 'anon_key': self.anon_key,
                'word_index': word_index, 'tier': 'letter', 'letter': letter,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        ).json()

    def test_letters_open_in_order_and_lower_the_word_score(self):
        first = self._post_letter(1, 1)
        self.assertEqual(first['status'], 'ok')
        self.assertIn('data-raddle-opened="B"', json.dumps(first).replace('\\"', '"'))
        # A repeated request opens nothing.
        self.assertEqual(self._post_letter(1, 1)['status'], 'duplicate')
        self.assertEqual(self._post_letter(1, 2)['status'], 'ok')
        # The last letter would solve the word by itself.
        self.assertEqual(self._post_letter(1, 3)['status'], 'no_more_letters')
        self.assertEqual(HintAttempt.objects.filter(anon_key=self.anon_key).count(), 2)

        self.assertTrue(self._post_word(1, 'BBB').json()['raddle_correct'])
        state = json.loads(ChainTaskState.objects.get(anon_key=self.anon_key).state)
        self.assertEqual(state['letters'], {'1': 2})
        self.assertAlmostEqual(state['total'], 0.6)
        self.assertEqual(self._post_letter(1, 3)['status'], 'already_solved')

    def test_letters_after_the_clue_never_take_more_than_the_word(self):
        self.assertEqual(self._post_assist(2, 1).json()['status'], 'ok')
        self.assertEqual(self._post_letter(2, 1)['status'], 'ok')
        self.assertEqual(self._post_letter(2, 2)['status'], 'ok')
        self._post_word(2, 'CCC')
        state = json.loads(ChainTaskState.objects.get(anon_key=self.anon_key).state)
        self.assertAlmostEqual(state['total'], 0.1)

    def test_tier_two_assist_explicitly_reports_auto_solved_word(self):
        clue = self._post_assist(1, 1)
        self.assertEqual(clue.status_code, 200)
        self.assertEqual(clue.json()['status'], 'ok')

        response = self._post_assist(1, 2)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'ok')
        self.assertTrue(data['raddle_auto_solved'])
        self.assertTrue(data['raddle_correct'])
        self.assertEqual(data['raddle_word_index'], 1)
        self.assertIn('attempt_id', data)
        self.assertIn('update_task_html_new', data)

        attempt = Attempt.manager.get(pk=data['attempt_id'])
        self.assertEqual(json.loads(attempt.text)['word'], 'BBB')

    def test_tier_two_assist_completion_returns_daily_timing_for_custom_game(self):
        DailySolveTiming.objects.create(
            game=self.game,
            task_group=self.tg,
            anon_key=self.anon_key,
            status=DailySolveTiming.STATUS_RUNNING,
            accumulated_ms=4000,
        )
        self.assertTrue(self._post_word(1, 'BBB').json()['raddle_correct'])
        self.assertEqual(self._post_assist(2, 1).json()['status'], 'ok')

        response = self._post_assist(2, 2)

        data = response.json()
        self.assertEqual(data['status'], 'ok')
        self.assertTrue(data['raddle_auto_solved'])
        self.assertEqual(data['daily_timing']['status'], DailySolveTiming.STATUS_COMPLETED)
        self.assertTrue(data['daily_timing']['completed'])
        self.assertTrue(data['replay_available'])

    def test_wrong_response_contract(self):
        resp = self._post_word(1, 'ZZZ')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertFalse(data['raddle_correct'])
        self.assertNotIn('raddle_needs_sync', data)
        self.assertEqual(data['raddle_word_index'], 1)
        self.assertNotIn('attempt_status', data)
        self.assertNotIn('update_task_html_new', data)
        self.assertEqual([event['goal'] for event in data['analytics_events']], ['game_start'])
        self.assertEqual(PlayerStartedGame.objects.filter(anon_key=self.anon_key).count(), 1)

    def test_wrong_after_progress_still_not_correct(self):
        """Неверное слово после частичного прогресса — не raddle_correct (status может быть Partial)."""
        self._post_word(1, 'BBB')
        resp = self._post_word(2, 'ZZZ')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertFalse(data['raddle_correct'])
        self.assertNotIn('raddle_needs_sync', data)
        self.assertEqual(data['raddle_word_index'], 2)
        self.assertNotIn('update_task_html_new', data)

    def test_duplicate_unsolved_contract(self):
        first = self._post_word(1, 'ZZZ')
        self.assertEqual(first.json()['status'], 'ok')
        self.assertFalse(first.json()['raddle_correct'])

        second = self._post_word(1, 'ZZZ')
        self.assertEqual(second.status_code, 200)
        data = second.json()
        self.assertEqual(data['status'], 'duplicate')
        self.assertNotIn('attempt_id', data)
        self.assertFalse(data['raddle_duplicate_solved'])
        self.assertEqual(data['raddle_word_index'], 1)
        self.assertNotIn('update_task_html_new', data)

    def test_duplicate_after_correct_is_solved_sync(self):
        first = self._post_word(1, 'BBB')
        self.assertTrue(first.json()['raddle_correct'])

        second = self._post_word(1, 'BBB')
        data = second.json()
        self.assertEqual(data['status'], 'duplicate')
        self.assertTrue(data['raddle_duplicate_solved'])
        self.assertEqual(data['raddle_word_index'], 1)
        self.assertIn('update_task_html_new', data)

    def _post_ok_verdict(self, word_index, word):
        return self.client.post(
            self.post_url,
            {
                'game_id': self.game.id,
                'anon_key': self.anon_key,
                'word_index': word_index,
                'word': word,
                'client_verdict': 'Ok',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_page_ok_on_word_already_solved_is_not_a_divergence(self):
        # Another tab or device solved the word first: the page was right.
        self._post_word(1, 'BBB')
        with patch('games.gameplay.client_checks._alert') as alert:
            data = self._post_ok_verdict(1, 'BBB').json()
        self.assertEqual(data['status'], 'duplicate')
        self.assertTrue(data['raddle_duplicate_solved'])
        alert.assert_not_called()

    def test_page_ok_on_repeated_unsolved_word_is_a_divergence(self):
        self._post_word(1, 'ZZZ')
        with patch('games.gameplay.client_checks._alert') as alert:
            data = self._post_ok_verdict(1, 'ZZZ').json()
        self.assertEqual(data['status'], 'duplicate')
        self.assertFalse(data['raddle_duplicate_solved'])
        alert.assert_called_once()

    def test_already_solved_retry_needs_sync_not_correct(self):
        self._post_word(1, 'BBB')
        # Другое слово по уже решённому индексу — не duplicate, но needs_sync.
        resp = self._post_word(1, 'ZZZ')
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertFalse(data['raddle_correct'])
        self.assertTrue(data['raddle_needs_sync'])
        self.assertEqual(data['raddle_word_index'], 1)

    def test_solved_word_persisted_in_chain_state(self):
        self._post_word(1, 'BBB')
        row = ChainTaskState.objects.get(
            anon_key=self.anon_key,
            task=self.task,
            game=self.game,
            game_mode='general',
        )
        state = json.loads(row.state)
        self.assertIn(1, state['solved_indices'])

    def test_wrong_attempt_saved_once(self):
        self._post_word(1, 'ZZZ')
        self._post_word(1, 'ZZZ')
        attempts = Attempt.manager.filter(
            task=self.task, anon_key=self.anon_key, game=self.game,
        )
        self.assertEqual(attempts.count(), 1)
        self.assertEqual(attempts.get().status, 'Wrong')

    def test_premature_correct_word_can_be_resent_when_playable(self):
        """Верное слово, сданное до playable (Wrong), не блокирует повтор — баг КАНАВА."""
        with patch('games.realtime.track_compat.track_task_change'):
            long_task = Task.objects.create(
                task_group=self.tg,
                number='2',
                task_type='raddle',
                checker=CheckerType.objects.get(pk='raddle'),
                points=1,
                checker_data=json.dumps(LONG_LADDER, ensure_ascii=False),
                answer='AAA\nBBB\nCCC\nDDD\nEEE',
            )
        url = '/send_attempt/{}/'.format(long_task.id)
        anon = 'raddle-premature-anon'
        attach_anon_cookie(self.client, anon)

        def post(word_index, word):
            return self.client.post(
                url,
                {
                    'game_id': self.game.id,
                    'anon_key': anon,
                    'word_index': word_index,
                    'word': word,
                },
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )

        premature = post(2, 'CCC')
        self.assertEqual(premature.json()['status'], 'ok')
        self.assertFalse(premature.json()['raddle_correct'])

        # ensure_ascii=True в старых посылках — семантический дубликат всё равно узнаём
        Attempt.manager.filter(task=long_task, anon_key=anon).update(
            text=json.dumps({'word_index': 2, 'word': 'CCC'}),  # default ensure_ascii=True
        )

        open_edge = post(1, 'BBB')
        self.assertTrue(open_edge.json()['raddle_correct'])

        again = post(2, 'CCC')
        data = again.json()
        self.assertEqual(data['status'], 'ok')
        self.assertTrue(data['raddle_correct'])
        self.assertEqual(data['raddle_word_index'], 2)
        self.assertIn('update_task_html_new', data)

        row = ChainTaskState.objects.get(
            anon_key=anon, task=long_task, game=self.game, game_mode='general',
        )
        self.assertIn(2, json.loads(row.state)['solved_indices'])

    def test_stale_not_playable_syncs_without_saving(self):
        """Устаревшая форма на середине: sync HTML, Attempt не пишется."""
        with patch('games.realtime.track_compat.track_task_change'):
            long_task = Task.objects.create(
                task_group=self.tg,
                number='3',
                task_type='raddle',
                checker=CheckerType.objects.get(pk='raddle'),
                points=1,
                checker_data=json.dumps(LONG_LADDER, ensure_ascii=False),
                answer='AAA\nBBB\nCCC\nDDD\nEEE',
            )
        url = '/send_attempt/{}/'.format(long_task.id)
        anon = 'raddle-stale-anon'
        attach_anon_cookie(self.client, anon)

        resp = self.client.post(
            url,
            {
                'game_id': self.game.id,
                'anon_key': anon,
                'word_index': 2,
                'word': 'CCC',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertFalse(data['raddle_correct'])
        self.assertTrue(data['raddle_needs_sync'])
        self.assertTrue(data.get('raddle_stale_ui'))
        self.assertIn('update_task_html_new', data)
        self.assertEqual(
            Attempt.manager.filter(task=long_task, anon_key=anon).count(),
            0,
        )

    def test_hint_attempts_for_task_use_one_query(self):
        hints = [
            Hint.objects.create(task=self.task, number=str(index))
            for index in range(1, 4)
        ]
        HintAttempt.objects.create(hint=hints[0], anon_key=self.anon_key)
        HintAttempt.objects.create(hint=hints[2], anon_key=self.anon_key)

        with CaptureQueriesContext(connection) as queries:
            hint_attempts = Attempt.manager.get_hint_attempts(
                team=None,
                user=None,
                anon_key=self.anon_key,
                task=self.task,
            )

        self.assertEqual(len(queries), 1)
        self.assertEqual([row.hint_id for row in hint_attempts], [hints[0].id, hints[2].id])


class RaddleDuplicateHelpersTests(TestCase):
    def test_payloads_match_across_ensure_ascii(self):
        from games.puzzles.raddle.engine import raddle_attempt_payloads_match, serialize_raddle_attempt_text

        raw_cyr = serialize_raddle_attempt_text(11, 'КАНАВА')
        escaped = json.dumps({'word_index': 11, 'word': 'КАНАВА'})  # ensure_ascii=True
        self.assertNotEqual(raw_cyr, escaped)
        self.assertTrue(raddle_attempt_payloads_match(raw_cyr, escaped))

    def test_blocks_wrong_but_not_premature_correct(self):
        from games.puzzles.raddle.engine import raddle_blocks_as_duplicate, serialize_raddle_attempt_text

        _ensure_fixtures()
        with patch('games.realtime.track_compat.track_task_change'):
            game = Game.objects.create(
                id='raddle_dup_helper',
                name='dup',
                author='t',
                author_extra='',
                project_id='sections',
                is_ready=True,
            )
            tg = TaskGroup.objects.create(label='raddle_dup_tg')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=1, name='L')
            task = Task.objects.create(
                task_group=tg,
                number='1',
                task_type='raddle',
                checker=CheckerType.objects.get(pk='raddle'),
                points=1,
                checker_data=json.dumps(LONG_LADDER, ensure_ascii=False),
                answer='AAA\nBBB\nCCC\nDDD\nEEE',
            )
        text_correct = serialize_raddle_attempt_text(2, 'CCC')
        text_wrong = serialize_raddle_attempt_text(2, 'ZZZ')
        state = json.dumps({'solved_indices': [0, 4], 'used_hints': [], 'total': 0})
        self.assertFalse(raddle_blocks_as_duplicate(
            text_correct, text_correct, task=task, state_raw=state,
        ))
        self.assertTrue(raddle_blocks_as_duplicate(
            text_wrong, text_wrong, task=task, state_raw=state,
        ))
        state_solved = json.dumps({'solved_indices': [0, 2, 4], 'used_hints': [], 'total': 1})
        self.assertTrue(raddle_blocks_as_duplicate(
            text_correct, text_correct, task=task, state_raw=state_solved,
        ))
