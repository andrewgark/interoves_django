"""«Сдаться» в адвенте и криптиках: после всех подсказок, авторский ответ, 0 баллов."""

from __future__ import annotations

from django.test import Client, TestCase

from games.console.games.simple_daily_sections import console_for
from games.daily.catalog.advent import ADVENT_GAME_ID
from games.daily.catalog.cryptic import CRYPTIC_GAME_ID
from games.gameplay.give_up import GIVE_UP_DESC
from games.gameplay.letter_hints import is_letter_hint
from games.models import Attempt, GameTaskGroup, Hint, Task
from games.sections.paths import section_progress_path
from games.tests.test_advent import _advent_day, _advent_game, _cryptic_game, _english, _user
from games.tests.test_cryptic_hints import CLUE, FORMULA, MARKUP


def _points(client, page, task, link_id):
    game = GameTaskGroup.objects.get(pk=link_id).game
    return Attempt.manager.get_attempts_info(
        team=None, user=page.wsgi_request.user, task=task, mode='general', game=game,
    ).get_result_points()


def _archive_row(client, game_id, number='1'):
    """Карточка дня в списке заданий раздела (заливка, «ок»)."""
    return client.get(section_progress_path(game_id)).json()['rows'][number]


class CrypticGiveUpTests(TestCase):
    def setUp(self):
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        self.console = console_for(CRYPTIC_GAME_ID)
        self.item = self.console.create(at_number=1, fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        self.task = Task.objects.get(task_group_id=self.item['task_group_id'])
        self.client = Client()
        self.client.force_login(_user('cryptic_quitter'))

    def _hint(self, number):
        return self.client.post('/send_hint_attempt/{}/'.format(self.task.pk),
                                {'hint_number': number, 'game_id': 'cryptic'}).json()

    def _give_up(self):
        return self.client.post('/give_up/{}/'.format(self.task.pk), {'game_id': 'cryptic'}).json()

    def _all_hints(self):
        for number in ('1', '2', '3'):
            self._hint(number)

    def test_only_after_all_hints(self):
        self.assertNotContains(self.client.get('/cryptic/1/'), 'give-up-btn')
        self.assertEqual(self._give_up()['status'], 'give_up_unavailable')
        for number in ('1', '2'):
            self._hint(number)
            self.assertNotContains(self.client.get('/cryptic/1/'), 'give-up-btn')
            self.assertEqual(self._give_up()['status'], 'give_up_unavailable')
        self._hint('3')
        page = self.client.get('/cryptic/1/')
        self.assertContains(page, 'give-up-btn')
        self.assertContains(page, 'action="/give_up/{}/"'.format(self.task.pk))
        self.assertFalse(Attempt.manager.filter(task=self.task).exists())

    def test_give_up_sends_the_answer_for_zero_points(self):
        self._all_hints()
        res = self._give_up()
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['attempt_status'], 'Ok')
        attempt = Attempt.manager.get(task=self.task)
        self.assertEqual(attempt.text, 'ЖЕМЧУЖИНА')
        page = self.client.get('/cryptic/1/')
        self.assertContains(page, 'Разбор')
        self.assertNotContains(page, 'give-up-btn')
        self.assertContains(page, '💡💡💡 Взято 3 подсказки')
        self.assertContains(page, '🏳️ Пришлось сдаться')
        self.assertContains(page, '&quot;gave_up&quot;:true')
        self.assertEqual(_points(self.client, page, self.task, self.item['link_id']), 0)
        # Нажатие ещё раз ничего не меняет.
        self.assertEqual(self._give_up()['status'], 'give_up_unavailable')

    def test_archive_card_of_a_given_up_day_is_solved(self):
        self._all_hints()
        self._give_up()
        row = _archive_row(self.client, CRYPTIC_GAME_ID)
        self.assertTrue(row['is_fully_solved'])
        self.assertEqual(row['row_class'], 'new-task--solved')

    def test_archive_card_of_a_solve_with_hints_is_solved(self):
        self._hint('1')
        self.client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'ЖЕМЧУЖИНА', 'game_id': 'cryptic'})
        row = _archive_row(self.client, CRYPTIC_GAME_ID)
        self.assertTrue(row['is_fully_solved'])
        self.assertEqual(row['row_class'], 'new-task--solved')

    def test_console_resave_keeps_the_give_up_penalty(self):
        self._all_hints()
        self._give_up()
        self.console.update(self.item['link_id'], fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        self.assertTrue(Hint.objects.filter(task=self.task, desc=GIVE_UP_DESC).exists())
        self.assertEqual(len([h for h in self.task.get_hints() if not is_letter_hint(h)]), 3)


class AdventGiveUpTests(TestCase):
    def setUp(self):
        _advent_game(start='2020-12-01T00:00:00+03:00')
        self.console = console_for(ADVENT_GAME_ID)
        self.item = _advent_day(1, answers='секрет\nтайна', keep_going='почти')
        self.task = Task.objects.get(task_group_id=self.item['task_group_id'])
        self.client = _english(Client())
        self.client.force_login(_user('advent_quitter'))

    def _set_hints(self, *hints):
        self.console.update(self.item['link_id'], hints=[
            {'key': 'n{}'.format(i), 'desc': '', 'text': text, 'penalty': '2', 'requires': []}
            for i, text in enumerate(hints)
        ])

    def test_day_without_hints_can_give_up_at_once(self):
        self.assertContains(self.client.get('/advent/1/'), 'give-up-btn')
        res = self.client.post('/give_up/{}/'.format(self.task.pk), {'game_id': 'advent'}).json()
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(Attempt.manager.get(task=self.task).text, 'секрет')
        page = self.client.get('/advent/1/')
        self.assertContains(page, '🏳️ Gave up')
        self.assertEqual(_points(self.client, page, self.task, self.item['link_id']), 0)
        self.assertEqual(_archive_row(self.client, ADVENT_GAME_ID)['row_class'], 'new-task--solved')

    def test_give_up_after_all_hints(self):
        self._set_hints('<p>первая</p>', '<p>вторая</p>')
        self.client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '1', 'game_id': 'advent'})
        self.assertNotContains(self.client.get('/advent/1/'), 'give-up-btn')
        self.client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '2', 'game_id': 'advent'})
        self.assertContains(self.client.get('/advent/1/'), 'give-up-btn')
        res = self.client.post('/give_up/{}/'.format(self.task.pk), {'game_id': 'advent'}).json()
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(Attempt.manager.get(task=self.task).text, 'секрет')
        page = self.client.get('/advent/1/')
        self.assertContains(page, '🏳️ Gave up')
        self.assertEqual(_points(self.client, page, self.task, self.item['link_id']), 0)
        # Редактор консоли не видит «сдаться» и не удаляет её, пересохраняя подсказки.
        self.console.update(self.item['link_id'], hints=[
            {'key': 'h{}'.format(h.pk), 'id': h.pk, 'desc': '', 'text': h.text, 'penalty': '2', 'requires': []}
            for h in self.task.get_hints()
        ])
        self.assertTrue(Hint.objects.filter(task=self.task, desc=GIVE_UP_DESC).exists())
        from games.console.games.day_hints import hints_payload
        self.assertEqual(len(hints_payload(self.task)), 2)


class ResultsCellTests(TestCase):
    def test_flag_instead_of_the_service_hint_number(self):
        from django.contrib.auth.models import User
        from django.template.loader import render_to_string

        from games.models import PersonalResultsParticipant

        participant = PersonalResultsParticipant(user=User.objects.create_user('results_quitter'))
        cell = {'cls': 'cell-no', 'n_attempts': 1, 'result_points': 0, 'hint_numbers': ['1', '2', '999']}
        html = render_to_string('site/partials/results_rows.html', {
            'teams_sorted': [participant],
            'team_to_place': {participant: 1},
            'team_to_score': {participant: 0},
            'team_to_cells': {participant: [cell]},
            'mode': 'general',
            'results_variant': 'standard',
        })
        self.assertIn('🏳️', html)
        self.assertIn('1, 2</sup>', html)
        self.assertNotIn('999', html)


class ShareCardTests(TestCase):
    def test_give_up_card_has_no_solve_time(self):
        from games.daily.page.share.card import build_advent_share_payload, build_cryptic_share_payload

        cryptic = build_cryptic_share_payload(
            number=5, elapsed_seconds=192, attempts=1, hints=2, hint_total=2, gave_up=True,
            clue=CLUE, enumeration='9',
        )
        self.assertEqual(cryptic['headline'], 'Криптик №5')
        self.assertEqual(cryptic['notice'], '🏳️ Пришлось сдаться')
        self.assertTrue(cryptic['gave_up'])
        self.assertEqual(cryptic['elapsed_compact'], '')
        advent = build_advent_share_payload(title='New Year Hunt', number=3, elapsed_seconds=60, gave_up=True)
        self.assertEqual(advent['headline'], 'New Year Hunt №3')
        self.assertEqual(advent['notice'], '🏳️ Пришлось сдаться')
        solved = build_cryptic_share_payload(number=5, elapsed_seconds=192, attempts=1)
        self.assertNotIn('gave_up', solved)
        self.assertIn('3:12', solved['headline'])


class RecheckAfterAnswerChangeTests(TestCase):
    def test_give_up_stays_solved_with_the_new_answer(self):
        _advent_game(start='2020-12-01T00:00:00+03:00')
        console = console_for(ADVENT_GAME_ID)
        item = _advent_day(1, answers='старый')
        task = Task.objects.get(task_group_id=item['task_group_id'])
        quitter, guesser = _english(Client()), Client()
        quitter.force_login(_user('advent_recheck_quitter'))
        guesser.force_login(_user('advent_recheck_guesser'))
        guesser.post('/send_attempt/{}/'.format(task.pk), {'text': 'старый', 'game_id': 'advent'})
        quitter.post('/send_attempt/{}/'.format(task.pk), {'text': 'догадка', 'game_id': 'advent'})
        self.assertEqual(quitter.post('/give_up/{}/'.format(task.pk), {'game_id': 'advent'}).json()['status'], 'ok')
        with self.captureOnCommitCallbacks(execute=True):
            console.update(item['link_id'], fields={'answers': 'новый'})
        by_text = {a.text: a.status for a in Attempt.manager.filter(task=task)}
        # Сдача получила новый ответ и осталась решённой; чужой старый ответ — нет.
        self.assertEqual(by_text, {'старый': 'Wrong', 'догадка': 'Wrong', 'новый': 'Ok'})
        self.assertContains(quitter.get('/advent/1/'), '🏳️ Gave up')
        row = next(r for r in console.rows() if r.link_id == item['link_id'])
        self.assertIn('Решили 1, сдались 1', row.summary)


class ConsoleSummaryTests(TestCase):
    def test_cryptic_line_counts_give_ups_among_solvers(self):
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        console = console_for(CRYPTIC_GAME_ID)
        item = console.create(at_number=1, fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        task = Task.objects.get(task_group_id=item['task_group_id'])
        for name, gives_up in (('a', False), ('b', True)):
            client = Client()
            client.force_login(_user('cryptic_sum_give_' + name))
            for number in ('1', '2', '3'):
                client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': number, 'game_id': 'cryptic'})
            if gives_up:
                client.post('/give_up/{}/'.format(task.pk), {'game_id': 'cryptic'})
            else:
                client.post('/send_attempt/{}/'.format(task.pk), {'text': 'жемчужина', 'game_id': 'cryptic'})
        row = next(r for r in console.rows() if r.link_id == item['link_id'])
        self.assertIn('Решили 2, с 💡 2, с 💡💡 2, с 💡💡💡 2, сдались 1', row.summary)

