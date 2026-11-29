from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from games.console.games.salad import (
    WordSaladSupportError,
    create_word_salad,
    delete_word_salad,
    get_word_salad_detail,
    list_word_salad_rows,
    reorder_word_salads,
    set_publish_start,
    update_word_salad,
)
from games.console.games.sections import get_sections_dashboard
from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.console.http.schedule import renumber_links
from games.daily.page.section import WORD_SALAD_GAME_ID
from games.models import CheckerType, Game, GameTaskGroup, HTMLPage, Project, Task, TaskGroup


def _setup_db():
    Project.objects.get_or_create(pk='sections', defaults={'name': 'sections'})
    CheckerType.objects.get_or_create(pk='word_salad')
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})


class WordSaladSupportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _setup_db()
        group = Group.objects.create(name=SUPPORT_CONSOLE_GROUP)
        user = User.objects.create_user(username='support-user', password='x')
        user.groups.add(group)
        cls.support_user = user

    def setUp(self):
        set_publish_start('2099-01-01')

    def test_sections_dashboard_includes_word_salad(self):
        rows = get_sections_dashboard()
        self.assertTrue(any(row.game_id == WORD_SALAD_GAME_ID for row in rows))

    def test_empty_dashboard_does_not_create_game_on_get(self):
        self.client.force_login(self.support_user)
        Game.objects.filter(pk=WORD_SALAD_GAME_ID).delete()
        response = self.client.get(reverse('support:word_salad'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(pk=WORD_SALAD_GAME_ID).exists())

    def test_update_theme_and_important_intro_are_separate(self):
        grid = 'A B C D\nH G F E\nI J K L\nP O N M'
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
            self.assertEqual(detail['theme'], '')
            self.assertEqual(detail['intro'], '')
            self.assertFalse(detail['intro_is_important'])
            updated = update_word_salad(
                detail['link_id'],
                theme='реки',
                grid_text=grid,
                words_text='ABCDEFGHIJKLMNOP',
                intro='Слова в единственном числе',
                intro_is_important=True,
            )
            self.assertEqual(updated['theme'], 'реки')
            self.assertEqual(updated['intro'], 'Слова в единственном числе')
            self.assertTrue(updated['intro_is_important'])
            row = list_word_salad_rows()[0]
            self.assertEqual(row.theme, 'реки')
            self.assertTrue(row.intro_is_important)
            task = Task.objects.get(pk=updated['task_id'])
            self.assertEqual(task.theme, 'реки')
            self.assertEqual(task.text, 'Слова в единственном числе')
            self.assertTrue(task.text_is_important)

            # intro omitted (older client) leaves the text untouched.
            untouched = update_word_salad(
                detail['link_id'], theme='реки', grid_text=grid, words_text='ABCDEFGHIJKLMNOP',
            )
            self.assertEqual(untouched['intro'], 'Слова в единственном числе')
            self.assertTrue(untouched['intro_is_important'])

            # The flag is meaningless without text.
            cleared = update_word_salad(
                detail['link_id'], theme='реки', grid_text=grid, words_text='ABCDEFGHIJKLMNOP',
                intro='', intro_is_important=True,
            )
            self.assertEqual(cleared['intro'], '')
            self.assertFalse(cleared['intro_is_important'])

    def test_save_from_a_page_without_near_answers_keeps_them(self):
        # A support tab opened before near-answers existed sends no such
        # field; its save must not wipe the list.
        self.client.force_login(self.support_user)
        body = {
            'theme': 'реки',
            'grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
            'words_text': 'ABCDEFGHIJKLMNOP',
            'rare_words_text': 'IJKL',
        }
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
            url = reverse('support:word_salad_save', kwargs={'link_id': detail['link_id']})
            response = self.client.post(
                url, data={**body, 'near_words_text': 'ABCD'}, content_type='application/json',
            )
            self.assertEqual(response.status_code, 200)
            response = self.client.post(
                url, data={**body, 'rare_words_text': 'EFGH'}, content_type='application/json',
            )
            self.assertEqual(response.status_code, 200)
            saved = get_word_salad_detail(detail['link_id'])
            self.assertEqual(saved['near_words_text'], 'ABCD')
            self.assertEqual(saved['rare_words_text'], 'EFGH')
            # An explicit empty field still clears the list.
            self.client.post(url, data={**body, 'near_words_text': ''}, content_type='application/json')
            self.assertEqual(get_word_salad_detail(detail['link_id'])['near_words_text'], '')

    def test_words_unordered_flag_saves_and_survives_a_save_without_it(self):
        self.client.force_login(self.support_user)
        body = {
            'theme': 'фраза',
            'grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
            'words_text': 'ABCDEFGHIJKLMNOP',
        }
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
            self.assertFalse(detail['words_unordered'])
            url = reverse('support:word_salad_save', kwargs={'link_id': detail['link_id']})
            response = self.client.post(
                url, data={**body, 'words_unordered': True}, content_type='application/json',
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(get_word_salad_detail(detail['link_id'])['words_unordered'])
            # A tab from before the flag sends no such field: keep it.
            self.client.post(url, data=body, content_type='application/json')
            self.assertTrue(get_word_salad_detail(detail['link_id'])['words_unordered'])
            self.client.post(
                url, data={**body, 'words_unordered': False}, content_type='application/json',
            )
            self.assertFalse(get_word_salad_detail(detail['link_id'])['words_unordered'])

    def test_save_endpoint_rejects_non_boolean_important_flag(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        response = self.client.post(
            reverse('support:word_salad_save', kwargs={'link_id': detail['link_id']}),
            data={
                'theme': 'реки',
                'intro': 'x',
                'intro_is_important': 'false',
                'grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
                'words_text': 'ABCDEFGHIJKLMNOP',
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_create_update_delete_word_salad(self):
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
            self.assertEqual(detail['words_count'], 1)
            updated = update_word_salad(
                detail['link_id'],
                theme='Тема: реки',
                grid_text='A B C D\nH G F E\nI J K L\nP O N M',
                words_text='ABCDEFGHIJKLMNOP',
                rare_words_text='ABCD',
            )
            self.assertEqual(updated['theme'], 'Тема: реки')
            self.assertEqual(updated['rare_words_text'], 'ABCD')
            self.assertEqual(list_word_salad_rows()[0].theme, 'Тема: реки')
            self.assertEqual(updated['name'], 'Салатик #1')
            self.assertEqual(updated['author'], '')
            named = update_word_salad(
                detail['link_id'],
                theme='Тема: реки',
                grid_text='A B C D\nH G F E\nI J K L\nP O N M',
                words_text='ABCDEFGHIJKLMNOP',
                rare_words_text='ABCD',
                author='Тест Автор',
            )
            self.assertEqual(named['author'], 'Тест Автор')
            task = Task.objects.get(pk=named['task_id'])
            self.assertEqual(task.tags.get('author'), 'Тест Автор')
            cleared = update_word_salad(
                detail['link_id'],
                theme='Тема: реки',
                grid_text='A B C D\nH G F E\nI J K L\nP O N M',
                words_text='ABCDEFGHIJKLMNOP',
                rare_words_text='ABCD',
                author='',
            )
            self.assertEqual(cleared['author'], '')
            task.refresh_from_db()
            self.assertFalse(task.tags.get('author'))
            self.assertEqual(TaskGroup.objects.get(pk=updated['task_group_id']).label, 'salad:1')
            delete_word_salad(detail['link_id'])
        with self.assertRaises(WordSaladSupportError):
            get_word_salad_detail(detail['link_id'])

    def test_update_rejects_invalid_puzzles_without_changing_task(self):
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        task = Task.objects.get(pk=detail['task_id'])
        original_checker_data = task.checker_data

        invalid_cases = (
            (
                'wrong grid size',
                'A B C D\nE F G H\nI J K L\nM N O',
                'ABCD',
                'ровно 16 букв',
            ),
            (
                'missing word path',
                'A B C D\nH G F E\nI J K L\nP O N M',
                'ZZZ',
                'дорожка',
            ),
            (
                'duplicate words',
                'A B C D\nH G F E\nI J K L\nP O N M',
                'ABCDEFGHIJKLMNOP\nABCDEFGHIJKLMNOP',
                'повторяться',
            ),
            (
                'removable initial cell',
                'A B C D\nH G F E\nI J K L\nP O N M',
                'ABCD',
                'можно убрать',
            ),
        )
        for label, grid_text, words_text, expected_error in invalid_cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(WordSaladSupportError, expected_error):
                    update_word_salad(
                        detail['link_id'],
                        theme='invalid',
                        grid_text=grid_text,
                        words_text=words_text,
                    )
                task.refresh_from_db()
                self.assertEqual(task.checker_data, original_checker_data)
                self.assertEqual(task.text, '')

    def test_repeating_same_puzzle_does_not_enqueue_another_recheck(self):
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
            update_word_salad(
                detail['link_id'],
                theme='Тема: реки',
                grid_text='A B C D\nH G F E\nI J K L\nP O N M',
                words_text='ABCDEFGHIJKLMNOP',
                rare_words_text='ABCD',
            )

        from games.models import WordSaladRecheckJob

        self.assertEqual(WordSaladRecheckJob.objects.count(), 1)
        update_word_salad(
            detail['link_id'],
            theme='Тема: реки',
            grid_text='A B C D\nH G F E\nI J K L\nP O N M',
            words_text='ABCDEFGHIJKLMNOP',
            rare_words_text='ABCD',
        )
        self.assertEqual(WordSaladRecheckJob.objects.count(), 1)

    def test_reorder_keeps_ids_and_updates_default_titles(self):
        with patch('games.realtime.track_compat.track_task_change'):
            first = create_word_salad()
            second = create_word_salad()
            third = create_word_salad()
            GameTaskGroup.objects.filter(pk=second['link_id']).update(name='Авторское название')

        rows = reorder_word_salads([
            third['link_id'],
            second['link_id'],
            first['link_id'],
        ])

        self.assertEqual(
            [row.link_id for row in rows],
            [third['link_id'], second['link_id'], first['link_id']],
        )
        self.assertEqual([row.number for row in rows], [1, 2, 3])
        self.assertEqual([row.name for row in rows], ['Салатик #1', 'Салатик #2', 'Салатик #3'])

    def test_reorder_parks_deferred_slots_that_hold_active_numbers(self):
        with patch('games.realtime.track_compat.track_task_change'):
            first = create_word_salad()
            second = create_word_salad()
            parked = create_word_salad()
            fourth = create_word_salad()
        parked_link = GameTaskGroup.objects.get(pk=parked['link_id'])
        parked_link.is_deferred = True
        parked_link.deferred_number = parked_link.number
        parked_link.save(update_fields=['is_deferred', 'deferred_number'])

        rows = reorder_word_salads([
            first['link_id'],
            fourth['link_id'],
            second['link_id'],
        ])

        active = [row for row in rows if not row.is_deferred]
        deferred = [row for row in rows if row.is_deferred]
        self.assertEqual(
            [row.link_id for row in active],
            [first['link_id'], fourth['link_id'], second['link_id']],
        )
        self.assertEqual([row.number for row in active], [1, 2, 3])
        self.assertEqual([row.number for row in deferred], [3])
        parked_link.refresh_from_db()
        self.assertTrue(parked_link.is_deferred)
        self.assertEqual(parked_link.deferred_number, '3')
        self.assertNotIn(parked_link.number, {'1', '2', '3'})

    def test_insert_and_delete_keep_numbers_contiguous(self):
        with patch('games.realtime.track_compat.track_task_change'):
            first = create_word_salad()
            second = create_word_salad()
            inserted = create_word_salad(at_number=2)

        self.assertEqual(
            [row.link_id for row in list_word_salad_rows()],
            [first['link_id'], inserted['link_id'], second['link_id']],
        )
        rows = delete_word_salad(inserted['link_id'])
        self.assertEqual([row.number for row in rows], [1, 2])
        self.assertEqual([row.link_id for row in rows], [first['link_id'], second['link_id']])
        self.assertEqual(GameTaskGroup.objects.get(pk=second['link_id']).name, 'Салатик #2')

    def test_preview_task_group_renders_word_salad_grid(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        response = self.client.get(detail['preview_url'])
        self.assertEqual(response.status_code, 200)
        self.assertIn('new-word-salad__cell', response.content.decode('utf-8'))
        self.assertIn('new-word-salad__word', response.content.decode('utf-8'))
        self.assertIn('data-preview-normalized=', response.content.decode('utf-8'))
        self.assertIn('new-word-salad__glyph', response.content.decode('utf-8'))
        self.assertIn('js/new_word_salad.js', response.content.decode('utf-8'))

    def test_create_word_salad_auto_creates_checker_type(self):
        CheckerType.objects.filter(pk='word_salad').delete()
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        self.assertTrue(CheckerType.objects.filter(pk='word_salad').exists())
        self.assertEqual(detail['words_count'], 1)

    def test_create_endpoint_returns_json_error(self):
        self.client.force_login(self.support_user)
        with patch('games.console.games.salad.create_word_salad', side_effect=WordSaladSupportError('boom')):
            response = self.client.post(reverse('support:word_salad_create'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response['Content-Type'].split(';')[0], 'application/json')
        self.assertEqual(response.json()['error'], 'boom')

    def test_invalid_save_endpoint_returns_400(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        response = self.client.post(
            reverse('support:word_salad_save', kwargs={'link_id': detail['link_id']}),
            data={
                'theme': '',
                'grid_text': 'A B C D',
                'words_text': 'ABCD',
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        self.assertIn('ровно 16 букв', response.json()['error'])

    def test_reorder_endpoint(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            first = create_word_salad()
            second = create_word_salad()
        response = self.client.post(
            reverse('support:word_salad_reorder'),
            data={'order': [second['link_id'], first['link_id']]},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row['link_id'] for row in response.json()['rows']],
            [second['link_id'], first['link_id']],
        )

    def test_renumber_uses_two_bulk_updates_for_changed_links(self):
        """MySQL-safe renumbering should park and finalize only moved links."""
        project = Project.objects.get(pk='sections')
        game = Game.objects.create(
            pk='schedule-links-test',
            name='Schedule links test',
            author='test',
            project=project,
        )
        links = [
            GameTaskGroup.objects.create(
                game=game,
                task_group=TaskGroup.objects.create(label=f'test:{number}'),
                number=str(number),
                name=f'#{number}',
            )
            for number in (1, 2, 3)
        ]

        with patch(
            'games.console.http.schedule.GameTaskGroup.objects.bulk_update',
            wraps=GameTaskGroup.objects.bulk_update,
        ) as bulk_update:
            renumber_links([links[0], links[2], links[1]])

        self.assertEqual(
            list(GameTaskGroup.objects.filter(game=game).order_by('number').values_list('number', flat=True)),
            ['1', '2', '3'],
        )
        self.assertEqual(bulk_update.call_count, 2)
        self.assertEqual(len(bulk_update.call_args_list[0].args[0]), 2)
        self.assertEqual(bulk_update.call_args_list[0].args[1], ['number', 'name'])
        self.assertEqual(len(bulk_update.call_args_list[1].args[0]), 2)
        self.assertEqual(bulk_update.call_args_list[1].args[1], ['number'])
        self.assertEqual(
            list(GameTaskGroup.objects.filter(game=game).order_by('number').values_list('name', flat=True)),
            ['#1', '#3', '#2'],
        )

    def test_published_salads_are_locked_but_future_salads_can_move(self):
        set_publish_start('2026-08-23')
        before = datetime(2026, 8, 22, 12, tzinfo=ZoneInfo('Europe/Moscow'))
        published = datetime(2026, 8, 23, 12, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch('games.realtime.track_compat.track_task_change'):
            first = create_word_salad(now=before)
            second = create_word_salad(now=before)
            third = create_word_salad(now=before)

        with self.assertRaisesRegex(WordSaladSupportError, 'уже вышедших'):
            reorder_word_salads(
                [second['link_id'], first['link_id'], third['link_id']],
                now=published,
            )
        with self.assertRaisesRegex(WordSaladSupportError, 'уже вышедший'):
            delete_word_salad(first['link_id'], now=published)
        with self.assertRaisesRegex(WordSaladSupportError, 'среди уже вышедших'):
            create_word_salad(at_number=1, now=published)

        rows = reorder_word_salads(
            [first['link_id'], third['link_id'], second['link_id']],
            now=published,
        )
        self.assertEqual(
            [row.link_id for row in rows],
            [first['link_id'], third['link_id'], second['link_id']],
        )

    def test_publish_start_endpoint_returns_updated_schedule(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            create_word_salad()
        response = self.client.post(
            reverse('support:word_salad_publish_start'),
            data={'publish_start': '2098-02-03'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['publish_start'], '2098-02-03')
        self.assertEqual(response.json()['rows'][0]['publish_date'], '2098-02-03')

    def test_dashboard_uses_schedule_cards_and_modal(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            create_word_salad()
        response = self.client.get(reverse('support:word_salad'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="dc-rows"')
        self.assertContains(response, 'support-schedule-list')
        self.assertContains(response, 'data-tab="published"')
        self.assertContains(response, 'dc-publish-start')
        self.assertContains(response, 'new-rules-modal')
        self.assertNotContains(response, 'dc-edit-name')
        self.assertContains(response, 'dc-edit-theme')
        self.assertContains(response, 'dc-edit-intro')
        self.assertContains(response, 'dc-edit-intro-important')
        self.assertContains(response, 'id="word-salad-recheck"')
        self.assertContains(response, reverse('support:word_salad_recheck', args=[0]).replace('/0/', '/{id}/'))
        self.assertContains(response, 'data-tab="sent"')
        self.assertContains(response, 'data-tab="revision"')
        self.assertContains(response, 'word_salad_grid_editor.js')
        self.assertContains(response, 'dc-offer-rare-words')

    def test_recheck_endpoint_rebuilds_empty_salad(self):
        self.client.force_login(self.support_user)
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            response = self.client.post(
                reverse('support:word_salad_recheck', kwargs={'link_id': detail['link_id']}),
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertEqual(response.json()['recheck']['actors'], 0)
        self.assertEqual(response.json()['recheck']['credited'], 0)
        receipt = response.json()['recheck']['queue_receipt']
        self.assertEqual(receipt['new_jobs'], 1)
        self.assertEqual(len(receipt['jobs']), 1)
        self.assertIn('/support/queues/api/jobs/', receipt['jobs'][0]['url'])
