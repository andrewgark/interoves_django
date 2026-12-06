"""Подсказки дня адвент-календаря: редактор консоли и страница игрока."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase

from games.console.games.simple_daily import SimpleDailyError
from games.console.games.simple_daily_sections import console_for
from games.console.http.constants import ADVENT_CONSOLE_GROUP
from games.daily.catalog.advent import ADVENT_GAME_ID
from games.models import Attempt, Game, Hint, HintAttempt, Task
from games.tests.test_advent import _advent_day, _advent_game, _english, _post, _user


def _hint(key, text, *, id=None, desc='', penalty='0.5', requires=()):
    return {'key': key, 'id': id, 'desc': desc, 'text': text, 'penalty': penalty, 'requires': list(requires)}


class AdventHintsConsoleTests(TestCase):
    def setUp(self):
        _advent_game()
        self.console = console_for(ADVENT_GAME_ID)
        self.item = _advent_day(1)
        self.task = Task.objects.get(task_group_id=self.item['task_group_id'])

    def _save(self, hints, **kw):
        return self.console.update(self.item['link_id'], hints=hints, **kw)

    def test_create_number_by_order_and_link_dependencies(self):
        item = self._save([
            _hint('n1', '<p>Посмотрите на картинку</p>', desc='про картинку', penalty='0.25'),
            _hint('n2', 'Второе слово', penalty='0,5', requires=['n1']),
        ])
        hints = item['hints']
        self.assertEqual([h['number'] for h in hints], ['1', '2'])
        self.assertEqual(hints[0]['desc'], 'про картинку')
        self.assertEqual([h['penalty'] for h in hints], ['0.25', '0.5'])
        self.assertEqual(hints[1]['requires'], [hints[0]['key']])
        self.assertEqual(hints[0]['taken'], 0)
        second = Hint.objects.get(task=self.task, number='2')
        self.assertEqual(second.points_penalty, Decimal('0.5'))
        self.assertEqual(list(second.required_hints.values_list('number', flat=True)), ['1'])
        self.assertEqual(self.console.rows()[0].hint_count, 2)

    def test_reorder_renumbers_and_keeps_ids_and_dependencies(self):
        first, second = self._save([
            _hint('n1', 'A'), _hint('n2', 'B', requires=['n1']),
        ])['hints']
        hints = self._save([
            _hint(second['key'], 'B', id=second['id'], requires=[first['key']]),
            _hint(first['key'], 'A2', id=first['id'], desc='первая'),
        ])['hints']
        self.assertEqual([h['id'] for h in hints], [second['id'], first['id']])
        self.assertEqual([h['number'] for h in hints], ['1', '2'])
        self.assertEqual(hints[0]['requires'], [first['key']])
        self.assertEqual(Hint.objects.get(pk=first['id']).text, 'A2')

    def test_cycles_self_links_and_bad_input_are_rejected(self):
        cases = [
            ([_hint('a', 'x', requires=['b']), _hint('b', 'y', requires=['a'])], 'по кругу'),
            ([_hint('a', 'x', requires=['a'])], 'от самой себя'),
            ([_hint('a', 'x', requires=['zzz'])], 'удалённой'),
            ([_hint('a', '')], 'нужен текст'),
            ([_hint('a', 'x', penalty='-1')], 'отрицательным'),
            ([_hint('a', 'x', penalty='много')], 'числом'),
            ([_hint('a', 'x', penalty='')], 'укажите штраф'),
            ([_hint('a', 'x', penalty='0.0001')], 'трёх знаков'),
            ([_hint('a', 'x', penalty='Infinity')], 'числом'),
        ]
        for hints, message in cases:
            with self.subTest(message=message), self.assertRaisesMessage(SimpleDailyError, message):
                self._save(hints)
        self.assertFalse(Hint.objects.filter(task=self.task).exists())

    def test_removing_a_hint_drops_it_and_its_dependants_keep_working(self):
        first, second = self._save([_hint('n1', 'A'), _hint('n2', 'B', requires=['n1'])])['hints']
        hints = self._save([_hint(second['key'], 'B', id=second['id'])])['hints']
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]['number'], '1')
        self.assertEqual(hints[0]['requires'], [])
        self.assertFalse(Hint.objects.filter(pk=first['id']).exists())

    def test_hints_saved_with_fields_and_omitted_hints_stay(self):
        self._save([_hint('n1', 'A')], fields={'answers': 'новый'})
        self.console.update(self.item['link_id'], fields={'text': '<p>другой</p>'})
        self.assertEqual(Hint.objects.filter(task=self.task).count(), 1)

    def test_same_hint_twice_is_refused(self):
        saved = self._save([_hint('n1', 'A')])['hints'][0]
        with self.assertRaisesMessage(SimpleDailyError, 'дважды'):
            self._save([
                _hint(saved['key'], 'A', id=saved['id']), _hint('other', 'B', id=saved['id']),
            ])

    def test_removing_a_hint_tells_open_pages(self):
        saved = self._save([_hint('n1', 'A')])['hints'][0]
        with patch('games.realtime.track_compat.track_task_change') as track:
            self._save([])
        track.assert_called_once()
        self.assertFalse(Hint.objects.filter(pk=saved['id']).exists())

    def test_foreign_hint_id_is_refused(self):
        other = _advent_day(2)
        other_hint = self.console.update(other['link_id'], hints=[_hint('n1', 'x')])['hints'][0]
        with self.assertRaisesMessage(SimpleDailyError, 'уже удалена'):
            self._save([_hint(other_hint['key'], 'x', id=other_hint['id'])])

    def test_cryptic_section_has_no_manual_hints(self):
        # Cryptic hints are built from the breakdown, not edited by hand.
        self.assertFalse(console_for('cryptic').section.manual_hints)

    def test_console_http_round_trip(self):
        client = Client()
        client.force_login(_user('advent_hint_editor', group=ADVENT_CONSOLE_GROUP))
        page = client.get('/support/advent/')
        self.assertContains(page, 'support_day_hints.js')
        self.assertContains(page, 'data-hints-add')
        response = _post(client, 'support:advent_save', {
            'hints': [_hint('n1', 'A', desc='первая')],
        }, self.item['link_id'])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['item']['hints'][0]['desc'], 'первая')
        self.assertEqual(response.json()['rows'][0]['hint_count'], 1)
        response = _post(client, 'support:advent_save', {
            'hints': [_hint('a', 'x', requires=['a'])],
        }, self.item['link_id'])
        self.assertEqual(response.status_code, 400)


class AdventHintsPlayerTests(TestCase):
    def test_player_takes_a_gated_hint_and_loses_its_points(self):
        _advent_game(start='2020-12-01T00:00:00+03:00')
        console = console_for(ADVENT_GAME_ID)
        item = _advent_day(1, answers='ёлка')
        console.update(item['link_id'], hints=[
            _hint('n1', '<p>Это дерево</p>', desc='что это', penalty='0.25'),
            _hint('n2', '<p>Зелёное</p>', penalty='0.5', requires=['n1']),
        ])
        task = Task.objects.get(task_group_id=item['task_group_id'])
        client = _english(Client())
        client.force_login(_user('advent_hint_player'))
        page = client.get('/advent/1/')
        self.assertContains(page, 'Hint #1 (что это)')
        self.assertContains(page, 'Available only after')
        self.assertNotContains(page, 'Это дерево')

        response = client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': '2', 'game_id': 'advent'})
        self.assertEqual(response.json()['status'], 'not_all_required_hints_taken')
        response = client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': '1', 'game_id': 'advent'})
        self.assertEqual(response.json()['status'], 'ok', response.content)
        self.assertContains(client.get('/advent/1/'), 'Это дерево')
        self.assertEqual(console.detail(item['link_id'])['hints'][0]['taken'], 1)

        response = client.post('/send_attempt/{}/'.format(task.pk), {'text': 'Ёлка', 'game_id': 'advent'})
        self.assertEqual(response.json().get('attempt_status'), 'Ok')
        self.assertTrue(HintAttempt.objects.filter(hint__task=task, is_real_request=True).exists())
        attempt = Attempt.manager.get(task=task)
        info = Attempt.manager.get_attempts_info(
            None, task, user=attempt.user, game=Game.objects.get(pk=ADVENT_GAME_ID),
        )
        # The day is worth 10 points; the hint took 0.25 of them.
        self.assertEqual(attempt.points, Decimal('10'))
        self.assertEqual(info.get_result_points(), Decimal('9.75'))
        # «Ваш результат»: the text and the picture both count the taken hint.
        page = client.get('/advent/1/')
        self.assertContains(page, '💡')
        self.assertContains(page, '1 hint used')

    def test_hint_after_solving_just_shows_its_text(self):
        _advent_game(start='2020-12-01T00:00:00+03:00')
        console = console_for(ADVENT_GAME_ID)
        item = _advent_day(1, answers='ёлка')
        console.update(item['link_id'], hints=[_hint('n1', '<p>Это дерево</p>', penalty='2')])
        task = Task.objects.get(task_group_id=item['task_group_id'])
        client = Client()
        client.force_login(_user('advent_hint_after'))
        response = client.post('/send_attempt/{}/'.format(task.pk), {'text': 'ёлка', 'game_id': 'advent'})
        self.assertEqual(response.json().get('attempt_status'), 'Ok')
        response = client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': '1', 'game_id': 'advent'})
        self.assertEqual(response.json()['status'], 'ok', response.content)
        taken = HintAttempt.objects.get(hint__task=task)
        self.assertIsNone(taken.replay_slot_id)
        self.assertFalse(taken.is_real_request)
        self.assertContains(client.get('/advent/1/'), 'Это дерево')
        attempt = Attempt.manager.get(task=task)
        info = Attempt.manager.get_attempts_info(
            None, task, user=attempt.user, game=Game.objects.get(pk=ADVENT_GAME_ID),
        )
        self.assertEqual(info.get_result_points(), Decimal('10'))

    def test_advent_share_card_names_taken_hints_only(self):
        from games.daily.page.share.card import build_advent_share_payload

        self.assertEqual(build_advent_share_payload(title='Hunt', number=1, attempts=2)['stats_line'], '')
        card = build_advent_share_payload(title='Hunt', number=1, attempts=2, hints=2)
        self.assertEqual(card['stats_line'], '2 подсказки')
        self.assertEqual(card['hint_count'], 2)


class AdventTenPointsTests(TestCase):
    def test_new_day_is_worth_ten_and_hints_default_to_two(self):
        _advent_game()
        item = _advent_day(1)
        task = Task.objects.get(task_group_id=item['task_group_id'])
        self.assertEqual((task.points, task.task_group.points), (10, 10))
        self.assertEqual(console_for(ADVENT_GAME_ID).section.hint_default_penalty, '2')

    def test_migration_scales_old_one_point_days(self):
        from importlib import import_module

        from django.apps import apps

        from games.models import DailyResultProjectionState, TaskGroup

        migration = import_module('games.migrations.0317_advent_ten_points')
        game = _advent_game(start='2020-12-01T00:00:00+03:00')
        item = _advent_day(1)
        task = Task.objects.get(task_group_id=item['task_group_id'])
        Task.objects.filter(pk=task.pk).update(points=1)
        TaskGroup.objects.filter(pk=task.task_group_id).update(points=1)
        hint = Hint.objects.create(task=task, number='1', text='x', points_penalty=Decimal('0.25'))
        user = _user('advent_old_solver')
        ok = Attempt.manager.create(task=task, user=user, game=game, text='ответ', status='Ok', points=1)
        wrong = Attempt.manager.create(task=task, user=user, game=game, text='нет', status='Wrong', points=0)
        state = DailyResultProjectionState.objects.create(
            game=game, task_group=task.task_group, is_valid=True, full_refresh_required=False,
        )
        migration.scale(apps, None)
        task.refresh_from_db()
        task.task_group.refresh_from_db()
        self.assertEqual((task.points, task.task_group.points), (10, 10))
        self.assertEqual(Attempt.manager.get(pk=ok.pk).points, 10)
        self.assertEqual(Attempt.manager.get(pk=wrong.pk).points, 0)
        hint.refresh_from_db()
        self.assertEqual(hint.points_penalty, Decimal('2.5'))
        state.refresh_from_db()
        self.assertFalse(state.is_valid)
        self.assertTrue(state.full_refresh_required)
        # Already ten: a second run changes nothing; the reverse restores one point.
        migration.scale(apps, None)
        self.assertEqual(Attempt.manager.get(pk=ok.pk).points, 10)
        migration.unscale(apps, None)
        self.assertEqual(Attempt.manager.get(pk=ok.pk).points, 1)
        hint.refresh_from_db()
        self.assertEqual(hint.points_penalty, Decimal('0.25'))
