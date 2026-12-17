import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin import site
from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import timezone

from games.club.offers.salad import reset_all_salad_progress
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
    PlayerCompletedGame,
    PlayerStartedGame,
    Project,
    ReplaySlot,
    Task,
    TaskGroup,
    Team,
)
from games.ops.analytics.identity import attach_anon_cookie
from games.ops.workers.jobs.recheck import recheck_word_salad_task
from games.puzzles.core.check_runtime import CheckerFactory
from games.puzzles.salad.rules import (
    EXTRA_FOUND_COMMENT,
    EXTRA_FOUND_TOOLTIP,
    NEAR_FOUND_COMMENT,
    NEAR_FOUND_TOOLTIP,
    OVERFLOW_HINT_SQUARE,
    RARE_FOUND_COMMENT,
    RARE_FOUND_TOOLTIP,
    add_longest_missing_words,
    archive_card_parts,
    build_ui_context,
    extra_found_word,
    hint_numbers_from_attempts,
    length_label,
    load_state,
    mask_for_word,
    result_square_for_hint_count,
    result_squares_for_state,
    ru_count_label,
    score_for_state,
    serialize_task_data,
    theme_from_text,
    validate_task_data,
    words_keep_order,
)
from games.puzzles.salad.submission import WordSaladChecker
from games.site.admin import TaskAdmin, WordSaladTaskForm
from games.site.pages.play.page import task_group_page
from games.site.views.game.attempt import check_attempt
from games.site.views.game.hint import process_send_hint_attempt
from games.site.views.game.render import render_new_ui_task_card_html
from games.task_group.task_group_context import build_task_group_task_context_dicts


def _setup_db():
    Project.objects.get_or_create(pk='sections', defaults={'name': 'sections'})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
    CheckerType.objects.get_or_create(pk='word_salad')


def _puzzle():
    return {
        'grid': ['A', 'B', 'C', 'D', 'H', 'G', 'F', 'E', 'I', 'J', 'K', 'L', 'P', 'O', 'N', 'M'],
        'words': ['ABCDEFGHIJKLMNOP'],
    }


def _path():
    return [0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12]


class WordSaladTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _setup_db()
        with patch('games.realtime.track_compat.track_task_change'):
            cls.game = Game.objects.create(
                id='word_salad_test',
                name='Word Salad test',
                author='test',
                author_extra='',
                project_id='sections',
                is_ready=True,
            )
            cls.tg = TaskGroup.objects.create(
                label='word_salad_tg', points=1, max_attempts=None,
            )
            GameTaskGroup.objects.create(game=cls.game, task_group=cls.tg, number=1, name='WS')
            cls.task = Task.objects.create(
                task_group=cls.tg,
                number='1',
                task_type='word_salad',
                checker=CheckerType.objects.get(pk='word_salad'),
                points=2,
                max_attempts=None,
                checker_data=json.dumps(_puzzle(), ensure_ascii=False),
                theme='Тема: алфавитная дорожка',
            )
        cls.team = Team.objects.create(name='word_salad_team', visible_name='W')

    def _post(self, path, data, **kwargs):
        key = data.get('anon_key')
        if key:
            attach_anon_cookie(self.client, key)
        return self.client.post(path, data, **kwargs)

    def test_daily_game_ids_are_always_general_mode(self):
        game = Game(
            id='salad', name='Салатик', author='test',
            project_id='sections', is_tournament=True,
        )
        game.save()
        game.refresh_from_db()
        self.assertFalse(game.is_tournament)

    def test_admin_save_enqueues_salad_recheck_with_dictionary_scan(self):
        salad, _ = Game.objects.get_or_create(
            id='salad',
            defaults={
                'name': 'Салатик', 'author': 'test', 'author_extra': '',
                'project_id': 'sections', 'is_ready': True,
            },
        )
        GameTaskGroup.objects.create(
            game=salad, task_group=self.tg, number='1', name='Салатик',
        )
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'], ['ABCDEFGHIJKLMNOP', 'ABCD'], ['ABCD'],
        )
        request = RequestFactory().post('/admin/games/task/{}/change/'.format(self.task.pk))
        with patch('games.ops.workers.jobs.salad.enqueue_word_salad_recheck') as enqueue:
            TaskAdmin(Task, site).save_model(request, self.task, SimpleNamespace(), change=True)

        enqueue.assert_called_once_with(
            task=self.task, game=salad, include_dictionary_scan=True,
        )

    def test_validate_task_data_accepts_puzzle(self):
        grid, words = validate_task_data(self.task.checker_data, '')
        self.assertEqual(len(grid), 16)
        self.assertEqual(len(words), 1)

    def test_mask_uses_white_square_emoji(self):
        self.assertEqual(mask_for_word('AB-CD'), '⬜⬜-⬜⬜')
        self.assertEqual(mask_for_word('AB-CD', reveal_count=2), 'AB-⬜⬜')

    def test_length_label_uses_hyphenated_parts(self):
        self.assertEqual(length_label('САМАРА'), '(6)')
        self.assertEqual(length_label('АБВ-ГДЕЖЗ'), '(3-5)')
        self.assertEqual(length_label('РОСТОВ-НА-ДОНУ'), '(6-2-4)')
        self.assertEqual(length_label(''), '')

    def test_ru_count_label(self):
        self.assertEqual(ru_count_label(1, 'слово', 'слова', 'слов'), '1 слово')
        self.assertEqual(ru_count_label(2, 'слово', 'слова', 'слов'), '2 слова')
        self.assertEqual(ru_count_label(5, 'слово', 'слова', 'слов'), '5 слов')
        self.assertEqual(ru_count_label(11, 'слово', 'слова', 'слов'), '11 слов')
        self.assertEqual(ru_count_label(21, 'слово', 'слова', 'слов'), '21 слово')
        self.assertEqual(ru_count_label(22, 'слово', 'слова', 'слов'), '22 слова')

    def test_archive_card_parts_split_theme_and_word_count(self):
        task = SimpleNamespace(
            theme='Тема: Города России',
            checker_data=json.dumps({
                'grid': _puzzle()['grid'],
                'words': ['КОСТРОМА', 'САМАРА'],
            }, ensure_ascii=False),
        )
        self.assertEqual(archive_card_parts(task), ('Города России', '2 слова'))
        title_only = SimpleNamespace(
            theme='Салатик #3',
            checker_data=json.dumps({
                'grid': _puzzle()['grid'],
                'words': ['ABCD'],
            }),
        )
        self.assertEqual(archive_card_parts(title_only), ('', '1 слово'))

    def test_theme_from_text_strips_prefix_and_titles(self):
        self.assertEqual(theme_from_text('Тема: Города России'), 'Города России')
        self.assertEqual(theme_from_text('города России'), 'города России')
        self.assertEqual(theme_from_text('Салатик #3'), '')
        self.assertEqual(theme_from_text('Словесный салат #12'), '')
        self.assertEqual(theme_from_text(''), '')

    def test_extra_found_word_uses_salad_noun_dictionary(self):
        from games.puzzles.salad.rules import load_extra_noun_set

        nouns = load_extra_noun_set()
        self.assertGreater(len(nouns), 10000)
        self.assertIn('КОТ', nouns)
        self.assertNotIn('БЕЖАТЬ', nouns)
        self.assertEqual(extra_found_word('кот', ['лиса'], rare_words=['КОТ']), '')
        self.assertEqual(extra_found_word('кот', ['лиса']), 'КОТ')
        self.assertEqual(extra_found_word('кот', ['КОТ']), '')
        self.assertEqual(extra_found_word('на', ['лиса']), '')
        self.assertEqual(extra_found_word('бежать', ['лиса']), '')
        self.assertEqual(extra_found_word('красивая', ['лиса']), '')

    def test_words_are_sorted_alphabetically(self):
        context = build_ui_context(
            _puzzle()['grid'],
            ['PONM', 'ABCD', 'IJK'],
        )
        self.assertEqual(str(context['word_points']), '1')
        self.assertEqual(str(context['hint_penalty']), '0.5')
        self.assertEqual(
            [word['normalized'] for word in context['words']],
            ['ABCD', 'IJK', 'PONM'],
        )
        self.assertEqual(context['result_squares'], '')

    def test_unordered_tag_keeps_stored_word_order(self):
        task = SimpleNamespace(tags={'words_unordered': True})
        self.assertTrue(words_keep_order(task))
        self.assertFalse(words_keep_order(SimpleNamespace(tags={})))
        self.assertFalse(words_keep_order(SimpleNamespace(tags=None)))
        context = build_ui_context(
            _puzzle()['grid'],
            ['PONM', 'ABCD', 'IJK'],
            keep_order=True,
        )
        self.assertTrue(context['words_keep_order'])
        self.assertEqual(
            [word['normalized'] for word in context['words']],
            ['PONM', 'ABCD', 'IJK'],
        )
        squares = result_squares_for_state(
            ['PONM', 'ABCD', 'IJK'],
            {'solved_indices': [0, 1, 2], 'hint_counts': {0: 1}},
            keep_order=True,
        )
        self.assertEqual(squares, '1️⃣🟩🟩')

    def test_result_squares_use_keycaps_for_hints(self):
        self.assertEqual(result_square_for_hint_count(0), '🟩')
        self.assertEqual(result_square_for_hint_count(1), '1️⃣')
        self.assertEqual(result_square_for_hint_count(10), '🔟')
        self.assertEqual(result_square_for_hint_count(11), OVERFLOW_HINT_SQUARE)
        words = ['PONM', 'ABCD', 'IJK']
        self.assertEqual(result_squares_for_state(words, {'solved_indices': [0, 2]}), '')
        squares = result_squares_for_state(
            words,
            {
                'solved_indices': [0, 1, 2],
                'hint_counts': {1: 0, 2: 3, 0: 12},
            },
        )
        self.assertEqual(squares, '🟩3️⃣*️⃣')
        context = build_ui_context(
            _puzzle()['grid'],
            words,
            {'solved_indices': [0, 1, 2], 'hint_counts': {2: 1}},
        )
        self.assertEqual(context['result_squares'], '🟩1️⃣🟩')

    def test_elapsed_label_from_first_to_last_attempt(self):
        started = timezone.now()
        context = build_ui_context(
            _puzzle()['grid'],
            ['PONM', 'ABCD', 'IJK'],
            {'solved_indices': [0, 1, 2], 'hint_counts': {2: 1}},
            attempts=[
                SimpleNamespace(time=started),
                SimpleNamespace(time=started + timedelta(seconds=226)),
            ],
        )
        self.assertEqual(context['elapsed_label'], '3м 46с')

    def test_admin_form_serializes_word_salad_fields(self):
        form = WordSaladTaskForm(
            data={
                'number': '2',
                'task_type': 'word_salad',
                'word_salad_grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
                'word_salad_words_text': 'ABCDEFGHIJKLMNOP\nABCD',
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        self.assertEqual(
            obj.checker_data,
            serialize_task_data(
                'A B C D\nH G F E\nI J K L\nP O N M',
                'ABCDEFGHIJKLMNOP\nABCD',
            ),
        )
        self.assertEqual(obj.answer, '')

    def test_admin_form_prefills_existing_word_salad(self):
        form = WordSaladTaskForm(instance=self.task)
        self.assertIn('A B C D', form['word_salad_grid_text'].value())
        self.assertIn('ABCDEFGHIJKLMNOP', form['word_salad_words_text'].value())
        self.assertEqual(form['word_salad_rare_words_text'].value() or '', '')

    def test_serialize_task_data_includes_rare_words(self):
        payload = json.loads(serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABCD',
        ))
        self.assertEqual(payload['rare_words'], ['ABCD'])
        scanned = json.loads(add_longest_missing_words(serialize_task_data(
            _puzzle()['grid'], _puzzle()['words'], 'ABCD',
        )))
        self.assertIn('longest_missing_words', scanned)

    def test_validate_rejects_rare_word_overlap(self):
        from games.puzzles.salad.rules import validate_puzzle
        with self.assertRaises(ValueError) as ctx:
            validate_puzzle(_puzzle()['grid'], _puzzle()['words'], _puzzle()['words'][0])
        self.assertIn('совпадать', str(ctx.exception))

    def test_serialize_task_data_includes_near_words(self):
        checker_data = serialize_task_data(_puzzle()['grid'], _puzzle()['words'], 'ABC', 'ABCD')
        payload = json.loads(checker_data)
        self.assertEqual(payload['rare_words'], ['ABC'])
        self.assertEqual(payload['near_words'], ['ABCD'])
        scanned = json.loads(add_longest_missing_words(checker_data))
        self.assertNotIn('ABCD', scanned['longest_missing_words'])
        self.assertNotIn('near_words', json.loads(
            serialize_task_data(_puzzle()['grid'], _puzzle()['words']),
        ))

    def test_validate_rejects_near_word_overlaps(self):
        from games.puzzles.salad.rules import validate_puzzle
        grid, words = _puzzle()['grid'], _puzzle()['words']
        with self.assertRaisesRegex(ValueError, 'обязательным ответом'):
            validate_puzzle(grid, words, '', words[0])
        with self.assertRaisesRegex(ValueError, 'одновременно'):
            validate_puzzle(grid, words, 'ABCD', 'ABCD')
        with self.assertRaisesRegex(ValueError, 'дорожка'):
            validate_puzzle(grid, words, '', 'AP')
        self.assertEqual(validate_puzzle(grid, words, 'ABC', 'ABCD'), (grid, words))

    def test_admin_form_serializes_near_words(self):
        form = WordSaladTaskForm(
            data={
                'number': '2',
                'task_type': 'word_salad',
                'word_salad_grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
                'word_salad_words_text': 'ABCDEFGHIJKLMNOP',
                'word_salad_near_words_text': 'ABCD',
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        self.assertEqual(json.loads(obj.checker_data)['near_words'], ['ABCD'])
        reopened = WordSaladTaskForm(instance=obj)
        self.assertEqual(reopened['word_salad_near_words_text'].value(), 'ABCD')

    def test_admin_form_serializes_rare_words(self):
        form = WordSaladTaskForm(
            data={
                'number': '2',
                'task_type': 'word_salad',
                'word_salad_grid_text': 'A B C D\nH G F E\nI J K L\nP O N M',
                'word_salad_words_text': 'ABCDEFGHIJKLMNOP',
                'word_salad_rare_words_text': 'ABCD',
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        self.assertEqual(json.loads(obj.checker_data)['rare_words'], ['ABCD'])

    def test_hint_attempt_updates_chain_state(self):
        attempt = Attempt(
            task=self.task,
            team=self.team,
            text=json.dumps({'action': 'hint', 'word_index': 0}),
            time=timezone.now(),
            game=self.game,
        )
        check_attempt(attempt)
        row = ChainTaskState.objects.get(task=self.task, team=self.team, game=self.game, game_mode='general')
        state = json.loads(row.state)
        self.assertEqual(state['hints'], [0])
        self.assertEqual(state['hint_counts'], {'0': 1})
        self.assertEqual(len(state['active']), 16)
        self.assertEqual(attempt.status, 'Partial')

    def test_second_hint_reveals_second_letter(self):
        for hint_number in (1, 2):
            attempt = Attempt(
                task=self.task,
                team=self.team,
                text=json.dumps({
                    'action': 'hint',
                    'word_index': 0,
                    'hint_number': hint_number,
                }),
                time=timezone.now(),
                game=self.game,
            )
            check_attempt(attempt)
        row = ChainTaskState.objects.get(
            task=self.task,
            team=self.team,
            game=self.game,
            game_mode='general',
        )
        state = json.loads(row.state)
        self.assertEqual(state['hint_counts'], {'0': 2})
        context = build_ui_context(_puzzle()['grid'], _puzzle()['words'], state)
        self.assertEqual(context['words'][0]['mask_html'], 'AB⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜')
        self.assertEqual(context['words'][0]['mask_chars'][:2], ['A', 'B'])
        self.assertEqual(context['words'][0]['mask_chars'][2], '⬜')
        self.assertEqual(context['words'][0]['next_hint_number'], 3)
        self.assertEqual(score_for_state(state), 0)
        attempts = list(Attempt.manager.filter(task=self.task, team=self.team).order_by('time', 'pk'))
        self.assertEqual(hint_numbers_from_attempts(attempts), ['1.1', '1.2'])

    def test_hint_endpoint_accepts_consecutive_letters(self):
        anon_key = 'word-salad-hints-test'
        for hint_number in (1, 2):
            with patch('games.site.views.game.attempt.track_actor_task_change'):
                response = self._post(
                    '/send_hint_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': anon_key,
                        'action': 'hint',
                        'word_index': 0,
                        'hint_number': hint_number,
                    },
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['status'], 'ok')
        state = json.loads(ChainTaskState.objects.get(
            task=self.task,
            anon_key=anon_key,
            game=self.game,
            game_mode='general',
        ).state)
        self.assertEqual(state['hint_counts'], {'0': 2})
        html = response.json()['update_task_html_new'][str(self.task.pk)]
        self.assertIn('data-tooltip="Узнать 3 букву"', html)
        self.assertIn('new-word-salad__hint-btn', html)
        self.assertIn('new-word-salad__pill', html)
        self.assertIn('new-word-salad__glyph">A</span>', html)
        self.assertIn('new-word-salad__glyph">B</span>', html)
        self.assertIn('new-word-salad__glyph is-blank', html)
        self.assertNotIn('new-word-salad__glyph">C</span>', html)

    def test_task_hint_endpoint_takes_hint_not_salad_move(self):
        hint = Hint.objects.create(task=self.task, number='1', desc='общая', text='Про алфавит', points_penalty=2)
        anon_key = 'word-salad-task-hint'
        with patch('games.site.views.game.hint.track_actor_task_change'):
            response = self._post(
                '/send_hint_attempt/{}/'.format(self.task.pk),
                {'game_id': self.game.pk, 'anon_key': anon_key, 'hint_number': '1'},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        self.assertTrue(HintAttempt.objects.filter(hint=hint, anon_key=anon_key).exists())
        self.assertFalse(Attempt.manager.filter(task=self.task, anon_key=anon_key).exists())
        self.assertIn('Про алфавит', response.json()['update_task_html_new'][str(self.task.pk)])

    def test_task_hint_penalty_adds_to_letter_hints(self):
        task_hint = Hint.objects.create(task=self.task, number='1', text='Про алфавит', points_penalty='0.5')
        HintAttempt.objects.create(hint=task_hint, team=self.team, is_real_request=True)
        for text in (
            {'action': 'hint', 'word_index': 0, 'hint_number': 1},
            {'action': 'solve', 'path': _path()},
        ):
            attempt = Attempt(task=self.task, team=self.team, text=json.dumps(text), time=timezone.now(), game=self.game)
            check_attempt(attempt)
        info = Attempt.manager.get_attempts_info(self.team, self.task, game=self.game)
        # (1 word - 0.5 letter) × 2 task points - 0.5 task hint.
        self.assertEqual(info.get_result_points(), Decimal('0.5'))
        self.assertEqual(info.get_hint_numbers(), ['1', '1.1'])

    def test_solve_attempt_prunes_grid_and_solves(self):
        attempt = Attempt(
            task=self.task,
            team=self.team,
            text=json.dumps({'action': 'solve', 'path': _path()}),
            time=timezone.now(),
            game=self.game,
        )
        check_attempt(attempt)
        row = ChainTaskState.objects.get(task=self.task, team=self.team, game=self.game, game_mode='general')
        state = json.loads(row.state)
        self.assertEqual(state['solved_indices'], [0])
        self.assertEqual(state['active'], [])
        self.assertEqual(attempt.status, 'Ok')
        # One word times the task's 2 points.
        self.assertEqual(attempt.points, 2)

    def test_one_hint_costs_half_a_point_times_task_points(self):
        hint = Attempt(
            task=self.task,
            team=self.team,
            text=json.dumps({'action': 'hint', 'word_index': 0, 'hint_number': 1}),
            time=timezone.now(),
            game=self.game,
        )
        check_attempt(hint)
        solve = Attempt(
            task=self.task,
            team=self.team,
            text=json.dumps({'action': 'solve', 'path': _path()}),
            time=timezone.now(),
            game=self.game,
        )
        check_attempt(solve)
        info = Attempt.manager.get_attempts_info(self.team, self.task, game=self.game)
        # (1 word - 0.5 hint) × 2 task points.
        self.assertEqual(solve.points, 1)
        self.assertEqual(info.get_result_points(), 1)
        self.assertEqual(info.get_result_attempt().pk, solve.pk)
        self.assertEqual(info.get_hint_numbers(), ['1.1'])
        from games.site.pages.results.compute import _new_results_compute
        results = _new_results_compute(self.game, mode='general')
        cell = results['team_to_cells'][self.team][0]
        self.assertEqual(cell['result_points'], 1)
        self.assertEqual(cell['hint_numbers'], ['1.1'])

    def test_build_ui_context_preserves_empty_active(self):
        grid, words = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            {'solved_indices': [0], 'hints': [], 'active': []},
        )['grid_rows'], build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            {'solved_indices': [0], 'hints': [], 'active': []},
        )['words']
        self.assertTrue(all(not cell['is_active'] for row in grid for cell in row))
        self.assertEqual(len(words), 1)

    def test_checker_factory_knows_word_salad(self):
        checker = CheckerFactory().create_checker(
            CheckerType.objects.get(pk='word_salad'),
            self.task.checker_data,
            None,
        )
        self.assertIsNotNone(checker)

    def test_hint_view_delegates_to_attempt_flow(self):
        request = RequestFactory().post(
            '/send_hint_attempt/{}/'.format(self.task.id),
            {'action': 'hint', 'word_index': 0, 'anon_key': 'anon-test'},
        )
        with patch('games.site.views.game.hint.get_public_task_or_404', return_value=self.task), patch(
            'games.site.views.game.attempt.process_send_attempt',
            return_value={'status': 'ok', 'task_id': self.task.id},
        ) as delegated:
            response = process_send_hint_attempt(request, self.task.id)
        self.assertEqual(response['status'], 'ok')
        delegated.assert_called_once()

    def test_correct_only_does_not_save_wrong_word_salad_path(self):
        response = self._post(
            '/send_attempt/{}/'.format(self.task.pk),
            {
                'game_id': self.game.pk,
                'anon_key': 'word-salad-auto-test',
                'action': 'solve',
                'path': json.dumps([0, 1]),
                'correct_only': '1',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        self.assertFalse(response.json()['word_salad_correct'])
        self.assertFalse(response.json().get('word_salad_extra'))
        self.assertFalse(Attempt.manager.filter(task=self.task, anon_key='word-salad-auto-test').exists())
        self.assertEqual(
            [event['goal'] for event in response.json()['analytics_events']],
            ['game_start'],
        )
        self.assertEqual(
            PlayerStartedGame.objects.filter(anon_key='word-salad-auto-test').count(),
            1,
        )

    def test_correct_only_saves_dictionary_extra(self):
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            with patch('games.site.views.game.attempt.track_actor_task_change'):
                response = self._post(
                    '/send_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': 'word-salad-extra-test',
                        'action': 'solve',
                        'path': json.dumps([0, 1, 2]),
                        'correct_only': '1',
                    },
                )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertFalse(payload['word_salad_correct'])
        self.assertEqual(payload['word_salad_extra'], 'ABC')
        self.assertTrue(payload.get('word_salad_keep_selection'))
        self.assertNotIn('update_task_html_new', payload)
        attempt = Attempt.manager.get(task=self.task, anon_key='word-salad-extra-test')
        self.assertEqual(attempt.status, 'Partial')
        self.assertEqual(attempt.comment, EXTRA_FOUND_COMMENT)
        self.assertEqual(attempt.points, 0)
        state = json.loads(ChainTaskState.objects.get(
            task=self.task,
            anon_key='word-salad-extra-test',
            game=self.game,
            game_mode='general',
        ).state)
        self.assertEqual(state['found_extra'], ['ABC'])
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            state,
        )
        self.assertEqual(ui['extra_words'], ['ABC'])
        self.assertEqual(ui['rare_words'], [])

    def test_sync_finds_persists_localstorage_extra(self):
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-sync-extra',
                    'action': 'sync_finds',
                    'words': json.dumps(['ABC', '????', 'ABC']),
                },
            )
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['word_salad_extras'], ['ABC'])
        self.assertEqual(payload['word_salad_rares'], [])
        self.assertEqual(payload['word_salad_credited']['extra'], ['ABC'])
        self.assertEqual(
            Attempt.manager.filter(task=self.task, anon_key='word-salad-sync-extra').count(),
            1,
        )
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            again = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-sync-extra',
                    'action': 'sync_finds',
                    'words': json.dumps(['ABC']),
                },
            )
        self.assertEqual(again.json()['word_salad_credited']['extra'], [])
        self.assertEqual(
            Attempt.manager.filter(task=self.task, anon_key='word-salad-sync-extra').count(),
            1,
        )

    def test_sync_finds_promotes_extra_word_to_rare(self):
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABC',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-sync-rare',
                    'action': 'sync_finds',
                    'words': json.dumps(['ABC']),
                },
            )
        payload = response.json()
        self.assertEqual(payload['word_salad_rares'], ['ABC'])
        self.assertEqual(payload['word_salad_extras'], [])
        self.assertEqual(payload['word_salad_credited']['rare'], ['ABC'])
        attempt = Attempt.manager.get(task=self.task, anon_key='word-salad-sync-rare')
        self.assertEqual(attempt.comment, RARE_FOUND_COMMENT)

    def test_sync_finds_uses_last_play_time(self):
        anon_key = 'word-salad-sync-stamp'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            solved = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(solved.json()['word_salad_correct'])
        original = Attempt.manager.get(task=self.task, anon_key=anon_key)
        last_play = timezone.now() - timedelta(hours=3)
        Attempt.manager.filter(pk=original.pk).update(time=last_play)
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'sync_finds',
                    'words': json.dumps(['ABC']),
                },
            )
        self.assertEqual(response.json()['word_salad_credited']['extra'], ['ABC'])
        extra = Attempt.manager.exclude(pk=original.pk).get(task=self.task, anon_key=anon_key)
        extra.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(original.time, last_play)
        self.assertEqual(extra.time, last_play)

    def test_sync_finds_completion_returns_daily_timing(self):
        anon_key = 'word-salad-sync-complete-timing'
        DailySolveTiming.objects.create(
            game=self.game,
            task_group=self.tg,
            anon_key=anon_key,
            status=DailySolveTiming.STATUS_RUNNING,
            accumulated_ms=3000,
        )
        with patch.dict('games.ops.analytics.events.GAME_KIND_BY_ID', {self.game.id: 'salad'}):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'sync_finds',
                    'words': json.dumps(['ABCDEFGHIJKLMNOP']),
                },
            )
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['word_salad_credited']['answer'], ['ABCDEFGHIJKLMNOP'])
        self.assertEqual(payload['daily_timing']['status'], DailySolveTiming.STATUS_COMPLETED)
        self.assertTrue(payload['daily_timing']['completed'])

    def test_queued_word_credits_unconfirmed_time_before_it_completes_the_game(self):
        # 2026-12-08, salad #109: the timer started, the network went away for
        # three minutes, and the next page sent the queued words. The last one
        # completed the game with the lease stale since the start: 0:00.
        from uuid import uuid4

        from games.daily.timing import ACTION_START, apply_timing_event

        anon_key = 'word-salad-offline-stretch'
        session_id = str(uuid4())
        apply_timing_event(
            game=self.game, task_group=self.tg, anon_key=anon_key,
            action=ACTION_START, session_id=session_id, event_id=str(uuid4()), seq=1,
        )
        timing = DailySolveTiming.objects.get(game=self.game, task_group=self.tg, anon_key=anon_key)
        started = timezone.now() - timedelta(minutes=3, seconds=20)
        timing.team_interval_started_at = started
        timing.save(update_fields=['team_interval_started_at'])
        timing.sessions.filter(session_id=session_id).update(
            started_at=started, last_heartbeat_at=started,
        )

        with patch.dict('games.ops.analytics.events.GAME_KIND_BY_ID', {self.game.id: 'salad'}), \
                patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                    'timing_session_id': session_id,
                    'timing_unconfirmed_ms': '190000',
                },
            )

        self.assertEqual(response.json()['status'], 'ok')
        self.assertTrue(response.json()['word_salad_correct'])
        timing.refresh_from_db()
        self.assertEqual(timing.status, DailySolveTiming.STATUS_COMPLETED)
        self.assertEqual(timing.client_credited_ms, 190000)
        self.assertGreaterEqual(timing.frozen_ms, 190000)

    def test_correct_only_saves_matching_word_salad_path(self):
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-auto-correct-test',
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        self.assertTrue(response.json()['word_salad_correct'])
        self.assertFalse(response.json().get('word_salad_keep_selection'))
        self.assertFalse(response.json().get('word_salad_extra'))
        self.assertEqual(
            Attempt.manager.filter(task=self.task, anon_key='word-salad-auto-correct-test').count(),
            1,
        )
        context = build_task_group_task_context_dicts(
            self.game,
            self.tg,
            [self.task],
            None,
            None,
            'word-salad-auto-correct-test',
            'general',
        )
        rendered_state = context['word_salad_data'][self.task.pk]
        self.assertTrue(rendered_state['is_complete'])
        self.assertEqual(rendered_state['active'], [])
        self.assertEqual(rendered_state['result_squares'], '🟩')
        self.assertEqual(rendered_state['elapsed_label'], '0с')
        html = response.json()['update_task_html_new'][str(self.task.pk)]
        self.assertEqual(html.count('data-word-salad-letter></span>'), 16)
        self.assertNotIn('new-word-salad__hint-btn', html)
        self.assertIn('data-word-salad-solved>Решено!</div>', html)
        self.assertIn('data-word-salad-extras', html)

    def test_saving_task_keeps_word_salad_chain_state_when_grid_is_unchanged(self):
        anon_key = 'word-salad-task-edit-reset'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            first = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(first.json()['word_salad_correct'])
        anon_key = Attempt.manager.get(task=self.task).anon_key
        chain = ChainTaskState.objects.filter(
            task=self.task,
            game=self.game,
            anon_key=anon_key,
        ).get()
        self.assertTrue(json.loads(chain.state)['solved_indices'])

        # A theme-only edit creates a new task revision, but the grid and the
        # historical attempts are unchanged, so the accumulated projection
        # remains authoritative.
        self.task.theme = 'Изменённая тема'
        self.task.save(update_fields=['theme'])
        chain.refresh_from_db()
        self.assertEqual(json.loads(chain.state)['solved_indices'], [0])
        self.assertEqual(json.loads(chain.state)['active'], [])
        self.assertIsNotNone(chain.last_attempt_id)

    def test_supported_salad_completion_returns_start_then_complete_once(self):
        anon_key = 'word-salad-onboarding-flow'
        with patch.dict('games.ops.analytics.events.GAME_KIND_BY_ID', {self.game.id: 'salad'}), patch(
            'games.site.views.game.attempt.track_actor_task_change'
        ):
            first = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
            repeated = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )

        self.assertEqual(
            [event['goal'] for event in first.json()['analytics_events']],
            ['game_start', 'game_complete'],
        )
        self.assertEqual(repeated.json()['status'], 'duplicate')
        self.assertEqual(repeated.json()['attempt_id'], Attempt.manager.get(task=self.task).id)
        self.assertNotIn('analytics_events', repeated.json())
        self.assertEqual(PlayerStartedGame.objects.filter(anon_key=anon_key).count(), 1)
        self.assertEqual(PlayerCompletedGame.objects.filter(anon_key=anon_key).count(), 1)

    def test_tournament_submit_without_max_attempts_does_not_500(self):
        original_start = self.game.start_time
        original_end = self.game.end_time
        self.game.start_time = timezone.now() - timedelta(hours=1)
        self.game.end_time = timezone.now() + timedelta(days=1)
        self.game.save(update_fields=['start_time', 'end_time'])
        self.assertEqual(self.game.get_current_mode(), 'tournament')
        try:
            with patch('games.site.views.game.attempt.track_actor_task_change'):
                solve = self._post(
                    '/send_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': 'word-salad-tournament-test',
                        'action': 'solve',
                        'path': json.dumps(_path()),
                        'correct_only': '1',
                    },
                )
                hint = self._post(
                    '/send_hint_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': 'word-salad-tournament-hint',
                        'action': 'hint',
                        'word_index': '0',
                    },
                )
        finally:
            self.game.start_time = original_start
            self.game.end_time = original_end
        self.assertEqual(solve.status_code, 200)
        self.assertEqual(solve.json()['status'], 'ok')
        self.assertTrue(solve.json()['word_salad_correct'])
        self.assertEqual(hint.status_code, 200)
        self.assertEqual(hint.json()['status'], 'ok')

    def test_public_task_group_renders_grid_and_words(self):
        request = RequestFactory().get(
            '/games/{}/1/?anon=word-salad-render-test'.format(self.game.pk),
        )
        request.user = AnonymousUser()
        request.session = {'play_mode_sections': 'personal'}
        with patch('games.site.pages.play.page.render', side_effect=lambda _request, _template, context: context):
            context = task_group_page(request, self.game.pk, '1')
        self.assertIn(self.task.pk, context['word_salad_data'])
        self.assertEqual(len(context['word_salad_data'][self.task.pk]['grid_rows']), 4)
        self.assertEqual(len(context['word_salad_data'][self.task.pk]['words']), 1)
        self.assertEqual(context['task_ui_by_task_id'][self.task.pk]['base_max'], 2)
        self.assertEqual(context['task_group_pager_label'], 'Word Salad test')

    def test_salad_group_of_an_ordinary_game_borrows_the_salad_rules(self):
        rules, _ = HTMLPage.objects.update_or_create(
            name='section_tutorial_word_salad', defaults={'html': '<p>Как играть в салатик</p>'},
        )
        Game.objects.update_or_create(
            id='salad',
            defaults={
                'name': 'Салатик', 'author': 'test', 'author_extra': '',
                'project_id': 'sections', 'is_ready': True, 'section_default_rules': rules,
            },
        )
        request = RequestFactory().get(
            '/games/{}/1/?anon=word-salad-rules-test'.format(self.game.pk),
        )
        request.user = AnonymousUser()
        request.session = {'play_mode_sections': 'personal'}
        with patch('games.site.pages.play.page.render', side_effect=lambda _request, _template, context: context):
            context = task_group_page(request, self.game.pk, '1')
        self.assertIn('Как играть в салатик', context['section_tutorial_html'])
        # Behind «?» only: a tournament does not open them over the board.
        self.assertTrue(context['rules_no_autoopen'])

    def test_salad_rules_name_the_5x5_grid_size(self):
        from games.site.pages import _salad_grid_size_text

        rules = 'Дана сетка <strong>4×4</strong> из букв.'
        five = Task(task_type='word_salad', checker_data=serialize_task_data(
            list('АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩ'), ['АБВ'],
        ))
        self.assertEqual(
            _salad_grid_size_text(rules, [five]), 'Дана сетка <strong>5×5</strong> из букв.',
        )
        self.assertEqual(_salad_grid_size_text(rules, [self.task]), rules)
        self.assertEqual(_salad_grid_size_text(rules, [five, self.task]), rules)

    def test_dynamic_word_salad_card_keeps_replay_run_namespace(self):
        slot = ReplaySlot.objects.create(
            team=self.team,
            game=self.game,
            task_group=self.tg,
            actor_key='team:{}'.format(self.team.pk),
        )
        request = RequestFactory().get('/games/{}/1/'.format(self.game.pk))
        request.user = AnonymousUser()
        html = render_new_ui_task_card_html(
            request,
            self.task,
            self.team,
            'general',
            game=self.game,
            replay_slot=slot,
        )
        self.assertIn('data-replay-run-id="{}"'.format(slot.run_id), html)

    def test_rare_word_is_persisted_without_points(self):
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABCD',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-rare-test',
                    'action': 'solve',
                    'path': json.dumps([0, 1, 2, 3]),
                    'correct_only': '1',
                },
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertFalse(payload.get('word_salad_correct'))
        self.assertEqual(payload.get('word_salad_rare'), 'ABCD')
        self.assertFalse(payload.get('word_salad_extra'))
        attempt = Attempt.manager.get(task=self.task, anon_key='word-salad-rare-test')
        self.assertEqual(attempt.status, 'Partial')
        self.assertEqual(attempt.points, 0)
        state = json.loads(ChainTaskState.objects.get(
            task=self.task,
            anon_key='word-salad-rare-test',
            game=self.game,
            game_mode='general',
        ).state)
        self.assertEqual(state['found_rare'], [0])
        self.assertEqual(state['found_rare_words'], ['ABCD'])
        self.assertEqual(state['solved_indices'], [])
        self.assertTrue(payload.get('word_salad_keep_selection'))
        self.assertNotIn('update_task_html_new', payload)
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            state,
            rare_words=['ABCD'],
        )
        self.assertEqual(ui['rare_tooltip'], RARE_FOUND_TOOLTIP)
        self.assertIn('Для решения не нужно', ui['rare_tooltip'])
        self.assertEqual(ui['extra_tooltip'], EXTRA_FOUND_TOOLTIP)
        self.assertEqual([word['normalized'] for word in ui['rare_words']], ['ABCD'])

    def test_found_extra_shows_as_rare_when_added_to_rare_list(self):
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            {'found_extra': ['ABCD']},
            rare_words=['ABCD'],
        )
        self.assertEqual([word['normalized'] for word in ui['rare_words']], ['ABCD'])
        self.assertEqual(ui['extra_words'], [])

    def test_found_rare_shows_as_extra_when_removed_from_rare_list(self):
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            {'found_rare': [0], 'found_rare_words': ['ABCD']},
            rare_words=[],
        )
        self.assertEqual(ui['rare_words'], [])
        self.assertEqual(ui['extra_words'], ['ABCD'])

    def test_near_answer_is_persisted_without_points_in_its_own_band(self):
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABC',
            'ABCD',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-near-test',
                    'action': 'solve',
                    'path': json.dumps([0, 1, 2, 3]),
                    'correct_only': '1',
                },
            )
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertFalse(payload.get('word_salad_correct'))
        self.assertEqual(payload.get('word_salad_rare'), 'ABCD')
        self.assertTrue(payload.get('word_salad_near'))
        self.assertTrue(payload.get('word_salad_keep_selection'))
        attempt = Attempt.manager.get(task=self.task, anon_key='word-salad-near-test')
        self.assertEqual(attempt.status, 'Partial')
        self.assertEqual(attempt.points, 0)
        self.assertEqual(attempt.comment, NEAR_FOUND_COMMENT)
        state = json.loads(ChainTaskState.objects.get(
            task=self.task,
            anon_key='word-salad-near-test',
            game=self.game,
            game_mode='general',
        ).state)
        # Side words share one index space: rares first, then near-answers.
        self.assertEqual(state['found_rare'], [1])
        self.assertEqual(state['found_rare_words'], ['ABCD'])
        self.assertEqual(state['solved_indices'], [])
        ui = build_ui_context(
            _puzzle()['grid'], _puzzle()['words'], state,
            rare_words=['ABC'], near_words=['ABCD'],
        )
        self.assertEqual(ui['rare_words'], [])
        self.assertEqual([word['normalized'] for word in ui['near_words']], ['ABCD'])
        self.assertEqual(ui['near_tooltip'], NEAR_FOUND_TOOLTIP)
        self.assertEqual(ui['rare_normalized'], ['ABC', 'ABCD'])
        self.assertEqual(ui['near_normalized'], ['ABCD'])

        request = RequestFactory().get('/games/{}/1/'.format(self.game.pk))
        request.user = AnonymousUser()
        html = render_new_ui_task_card_html(
            request, self.task, None, 'general',
            anon_key='word-salad-near-test', game=self.game,
        )
        self.assertIn('data-near-words="ABCD"', html)
        self.assertIn('>Почти ответ</h3>', html)
        self.assertIn('new-word-salad__rare is-near', html)

    def test_found_word_follows_its_list_between_rare_and_near(self):
        state = {'found_rare': [0], 'found_rare_words': ['ABCD']}
        ui = build_ui_context(
            _puzzle()['grid'], _puzzle()['words'], state,
            rare_words=[], near_words=['ABCD'],
        )
        self.assertEqual(ui['rare_words'], [])
        self.assertEqual([word['normalized'] for word in ui['near_words']], ['ABCD'])
        self.assertEqual(ui['extra_words'], [])

    def test_side_finds_go_by_name_when_an_edit_shifts_the_lists(self):
        # ABCD was found as a near-answer while the side list was [ABC, ABCD],
        # so it sits at index 1. A new rare word DEF now takes index 1.
        state = {'found_rare': [1], 'found_rare_words': ['ABCD']}
        ui = build_ui_context(
            _puzzle()['grid'], _puzzle()['words'], state,
            rare_words=['ABC', 'DEF'], near_words=['ABCD'],
        )
        self.assertEqual(ui['rare_words'], [])
        self.assertEqual([word['normalized'] for word in ui['near_words']], ['ABCD'])

        checker_data = serialize_task_data(_puzzle()['grid'], _puzzle()['words'], 'ABC\nDEF', 'ABCD')
        found = WordSaladChecker(checker_data, json.dumps(state)).check(
            json.dumps({'action': 'solve', 'path': [3, 7, 6]}), None,
        )
        self.assertEqual(found.status, 'Partial')
        self.assertEqual(found.comment, RARE_FOUND_COMMENT)
        self.assertEqual(load_state(found.state)['found_rare'], [1, 2])
        self.assertEqual(load_state(found.state)['found_rare_words'], ['ABCD', 'DEF'])
        again = WordSaladChecker(checker_data, json.dumps(state)).check(
            json.dumps({'action': 'solve', 'path': [0, 1, 2, 3]}), None,
        )
        self.assertEqual(again.comment, 'Слово уже открыто')

    def test_legacy_side_finds_without_names_still_read_their_indices(self):
        ui = build_ui_context(
            _puzzle()['grid'], _puzzle()['words'], {'found_rare': [0]},
            rare_words=['ABCD'],
        )
        self.assertEqual([word['normalized'] for word in ui['rare_words']], ['ABCD'])

    def test_sync_finds_promotes_extra_word_to_near_answer(self):
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'], _puzzle()['words'], '', 'ABC',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-sync-near',
                    'action': 'sync_finds',
                    'words': json.dumps(['ABC']),
                },
            )
        payload = response.json()
        self.assertEqual(payload['word_salad_rares'], ['ABC'])
        self.assertEqual(payload['word_salad_extras'], [])
        self.assertEqual(payload['word_salad_credited']['near'], ['ABC'])
        attempt = Attempt.manager.get(task=self.task, anon_key='word-salad-sync-near')
        self.assertEqual(attempt.comment, NEAR_FOUND_COMMENT)

    def test_clear_selection_when_answer_found_even_if_letters_stay(self):
        original = self.task.checker_data
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            ['ABCD', 'DCBA'],
        )
        self.task.save(update_fields=['checker_data'])
        try:
            with patch('games.site.views.game.attempt.track_actor_task_change'):
                response = self._post(
                    '/send_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': 'word-salad-clear-selection',
                        'action': 'solve',
                        'path': json.dumps([0, 1, 2, 3]),
                        'correct_only': '1',
                    },
                )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertTrue(payload.get('word_salad_correct'))
            self.assertFalse(payload.get('word_salad_keep_selection'))
            self.assertIn('update_task_html_new', payload)
            state = json.loads(ChainTaskState.objects.get(
                task=self.task,
                anon_key='word-salad-clear-selection',
                game=self.game,
                game_mode='general',
            ).state)
            self.assertEqual(state['solved_indices'], [0])
            self.assertEqual(state['active'], [0, 1, 2, 3])
        finally:
            self.task.checker_data = original
            self.task.save(update_fields=['checker_data'])

    def test_section_games_use_task_type_name_in_pager(self):
        from games.site.pages.game.progress import _task_group_page_nav_context

        for game_id, label in (
            ('replacements', 'Замены'),
            ('walls', 'Стены'),
            ('palindromes', 'Палиндромы'),
        ):
            with self.subTest(game_id=game_id):
                game = Game(
                    id=game_id,
                    name=label,
                    project_id='sections',
                )
                context = _task_group_page_nav_context(game)
                self.assertEqual(context['task_group_pager_label'], label)
                self.assertEqual(context['task_group_results_label'], 'Результаты')
                self.assertNotIn('Набор', ' '.join(map(str, context.values())))

    def test_word_salad_game_uses_named_pager(self):
        old_id = self.game.id
        self.game.id = 'salad'
        try:
            from games.site.pages.game.progress import _task_group_page_nav_context
            context = _task_group_page_nav_context(self.game)
        finally:
            self.game.id = old_id
        self.assertEqual(context['task_group_pager_label'], 'Салатик')

    def test_admin_changelist_renders_word_salad_attempts(self):
        Attempt.manager.create(
            team=self.team,
            task=self.task,
            game=self.game,
            text=json.dumps({'action': 'solve', 'path': _path()}),
            status='Ok',
        )
        Attempt.manager.create(
            team=self.team,
            task=self.task,
            game=self.game,
            text=json.dumps({'action': 'hint', 'word_index': 0}),
            status='Wrong',
        )
        User.objects.create_superuser('ws_admin', 'ws_admin@example.com', 'secret')
        self.client.force_login(User.objects.get(username='ws_admin'))
        response = self.client.get('/admin/games/attempt/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ABCDEFGHIJKLMNOP')
        self.assertContains(response, 'Подсказка слова 1')

    def test_recheck_credits_new_words_at_last_ok_time(self):
        anon_key = 'word-salad-recheck-complete'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(response.json()['word_salad_correct'])
        original = Attempt.manager.get(task=self.task, anon_key=anon_key)
        last_ok_time = timezone.now() - timedelta(hours=2)
        extra_time = last_ok_time + timedelta(minutes=8)
        Attempt.manager.filter(pk=original.pk).update(time=last_ok_time)
        extra = Attempt(
            anon_key=anon_key,
            task=self.task,
            game=self.game,
            text=json.dumps({'action': 'solve', 'path': [4, 5, 6]}),
            status='Wrong',
            points=0,
        )
        extra.save()
        Attempt.manager.filter(pk=extra.pk).update(time=extra_time)

        payload = json.loads(self.task.checker_data)
        payload['words'] = ['ABCDEFGHIJKLMNOP', 'ABCD']
        self.task.checker_data = json.dumps(payload, ensure_ascii=False)
        self.task.save(update_fields=['checker_data'])

        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            stats = recheck_word_salad_task(self.task, game=self.game, notify=False)
        self.assertEqual(stats['actors'], 1)
        self.assertEqual(stats['credited'], 1)

        attempts = list(
            Attempt.manager.filter(task=self.task, anon_key=anon_key).order_by('time', 'id')
        )
        self.assertEqual(len(attempts), 3)
        original.refresh_from_db()
        extra.refresh_from_db()
        synthetic = next(item for item in attempts if item.pk not in {original.pk, extra.pk})
        self.assertEqual(original.time, last_ok_time)
        self.assertEqual(synthetic.time, last_ok_time)
        self.assertEqual(extra.time, extra_time)
        self.assertEqual(extra.pk, attempts[-1].pk)
        self.assertEqual(synthetic.status, 'Ok')
        self.assertEqual(
            sorted(json.loads(synthetic.state)['solved_indices']),
            [0, 1],
        )
        last_ok = max(
            (item.time for item in attempts if item.status == 'Ok' and item.time is not None),
        )
        self.assertEqual(last_ok, last_ok_time)
        chain = ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        )
        self.assertEqual(sorted(json.loads(chain.state)['solved_indices']), [0, 1])

        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            again = recheck_word_salad_task(self.task, game=self.game, notify=False)
        self.assertEqual(again['credited'], 0)
        self.assertEqual(
            Attempt.manager.filter(task=self.task, anon_key=anon_key).count(),
            3,
        )

    def test_recheck_keeps_official_and_replay_namespaces_separate(self):
        user = User.objects.create_user(
            username='word-salad-recheck-replay-user',
            password='secret',
        )
        slot = ReplaySlot.objects.create(
            user=user,
            game=self.game,
            task_group=self.tg,
            actor_key='user:{}'.format(user.pk),
        )
        text = json.dumps({'action': 'solve', 'path': _path()})
        Attempt.manager.create(
            user=user,
            task=self.task,
            game=self.game,
            text=text,
            status='Wrong',
            points=0,
        )
        Attempt.manager.create(
            user=user,
            task=self.task,
            game=self.game,
            replay_slot=slot,
            text=text,
            status='Wrong',
            points=0,
        )

        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            stats = recheck_word_salad_task(self.task, game=self.game, notify=False)

        self.assertEqual(stats['actors'], 2)
        self.assertEqual(
            Attempt.manager.filter(task=self.task, user=user, replay_slot__isnull=True).count(),
            1,
        )
        self.assertEqual(
            Attempt.manager.filter(task=self.task, user=user, replay_slot=slot).count(),
            1,
        )
        for replay_slot in (None, slot):
            state = ChainTaskState.objects.get(
                task=self.task,
                user=user,
                game=self.game,
                game_mode='general',
                replay_slot=replay_slot,
            )
            self.assertEqual(json.loads(state.state)['solved_indices'], [0])

    def test_answer_list_edit_keeps_chain_state_until_recheck(self):
        anon_key = 'word-salad-answer-list-edit'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(response.json()['word_salad_correct'])
        anon_key = Attempt.manager.get(task=self.task).anon_key
        before = ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        )
        self.assertEqual(json.loads(before.state)['solved_indices'], [0])

        payload = json.loads(self.task.checker_data)
        payload['words'] = ['ABCDEFGHIJKLMNOP', 'ABCD']
        self.task.checker_data = json.dumps(payload, ensure_ascii=False)
        with patch('games.realtime.track_compat.track_task_change'):
            self.task.save(update_fields=['checker_data'])

        # Saving only the answer set must not make the player appear to have
        # lost the already solved grid while the recheck is being run.
        before.refresh_from_db()
        self.assertEqual(json.loads(before.state)['solved_indices'], [0])

        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            recheck_word_salad_task(self.task, game=self.game, notify=False)
        after = ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        )
        self.assertEqual(json.loads(after.state)['solved_indices'], [0, 1])

    def test_grid_edit_resets_word_salad_chain_state(self):
        anon_key = 'word-salad-grid-edit'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(response.json()['word_salad_correct'])
        anon_key = Attempt.manager.get(task=self.task).anon_key
        payload = json.loads(self.task.checker_data)
        payload['grid'][0], payload['grid'][1] = payload['grid'][1], payload['grid'][0]
        self.task.checker_data = json.dumps(payload, ensure_ascii=False)
        with patch('games.realtime.track_compat.track_task_change'):
            self.task.save(update_fields=['checker_data'])
        state = ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        )
        self.assertEqual(json.loads(state.state)['solved_indices'], [])

    def test_reset_all_progress_rotates_task_revision_for_browser_caches(self):
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': 'word-salad-reset-cache',
                    'action': 'solve',
                    'path': json.dumps(_path()),
                    'correct_only': '1',
                },
            )
        self.assertTrue(response.json()['word_salad_correct'])
        old_revision = self.task.attempt_revision

        stats = reset_all_salad_progress(task=self.task, game_id=self.game.pk)

        self.assertEqual(stats['attempts'], 1)
        self.assertEqual(stats['chains'], 1)
        self.task.refresh_from_db()
        self.assertNotEqual(self.task.attempt_revision, old_revision)
        self.assertFalse(Attempt.manager.filter(task=self.task).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=self.task).exists())

    def test_recheck_does_not_complete_unfinished_actor(self):
        anon_key = 'word-salad-recheck-hint'
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            hint = self._post(
                '/send_hint_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'hint',
                    'word_index': '0',
                },
            )
        self.assertEqual(hint.status_code, 200)
        payload = json.loads(self.task.checker_data)
        payload['words'] = ['ABCDEFGHIJKLMNOP', 'ABCD']
        self.task.checker_data = json.dumps(payload, ensure_ascii=False)
        self.task.save(update_fields=['checker_data'])

        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            stats = recheck_word_salad_task(self.task, game=self.game, notify=False)
        self.assertEqual(stats['credited'], 0)
        attempts = list(Attempt.manager.filter(task=self.task, anon_key=anon_key))
        self.assertEqual(len(attempts), 1)
        self.assertNotEqual(attempts[0].status, 'Ok')
        state = json.loads(attempts[0].state or '{}')
        self.assertEqual(state.get('solved_indices') or [], [])

    def test_recheck_promotes_extra_to_rare(self):
        anon_key = 'word-salad-recheck-extra-to-rare'
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABC'})):
            with patch('games.site.views.game.attempt.track_actor_task_change'):
                response = self._post(
                    '/send_attempt/{}/'.format(self.task.pk),
                    {
                        'game_id': self.game.pk,
                        'anon_key': anon_key,
                        'action': 'solve',
                        'path': json.dumps([0, 1, 2]),
                        'correct_only': '1',
                    },
                )
        self.assertEqual(response.json().get('word_salad_extra'), 'ABC')
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABC',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            recheck_word_salad_task(self.task, game=self.game, notify=False)
        attempt = Attempt.manager.get(task=self.task, anon_key=anon_key)
        self.assertEqual(attempt.status, 'Partial')
        self.assertEqual(attempt.comment, RARE_FOUND_COMMENT)
        state = json.loads(ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        ).state)
        self.assertEqual(state['found_rare'], [0])
        self.assertEqual(state['found_rare_words'], ['ABC'])
        self.assertEqual(state['found_extra'], [])
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            state,
            rare_words=['ABC'],
        )
        self.assertEqual([word['normalized'] for word in ui['rare_words']], ['ABC'])
        self.assertEqual(ui['extra_words'], [])

    def test_recheck_demotes_rare_to_extra(self):
        anon_key = 'word-salad-recheck-rare-to-extra'
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
            'ABCD',
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.site.views.game.attempt.track_actor_task_change'):
            response = self._post(
                '/send_attempt/{}/'.format(self.task.pk),
                {
                    'game_id': self.game.pk,
                    'anon_key': anon_key,
                    'action': 'solve',
                    'path': json.dumps([0, 1, 2, 3]),
                    'correct_only': '1',
                },
            )
        self.assertEqual(response.json().get('word_salad_rare'), 'ABCD')
        self.task.checker_data = serialize_task_data(
            _puzzle()['grid'],
            _puzzle()['words'],
        )
        self.task.save(update_fields=['checker_data'])
        with patch('games.puzzles.salad.rules.load_extra_noun_set', return_value=frozenset({'ABCD'})):
            with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
                recheck_word_salad_task(self.task, game=self.game, notify=False)
        attempt = Attempt.manager.get(task=self.task, anon_key=anon_key)
        self.assertEqual(attempt.status, 'Partial')
        self.assertEqual(attempt.comment, EXTRA_FOUND_COMMENT)
        state = json.loads(ChainTaskState.objects.get(
            task=self.task, anon_key=anon_key, game=self.game, game_mode='general',
        ).state)
        self.assertEqual(state['found_rare'], [])
        self.assertEqual(state['found_extra'], ['ABCD'])
        ui = build_ui_context(
            _puzzle()['grid'],
            _puzzle()['words'],
            state,
        )
        self.assertEqual(ui['rare_words'], [])
        self.assertEqual(ui['extra_words'], ['ABCD'])


class WordSaladManyWordsTests(SimpleTestCase):
    """Word indices are not grid cells: a salad may have more than 16 words."""

    DATA = json.dumps({
        'grid': list('IGTEQAIOOBOZBOSA'),
        'words': [
            'GQ', 'GT', 'AZ', 'ZI', 'IE', 'EOO', 'QOOO', 'AZO', 'IQBA',
            'IAG', 'OOT', 'IOOSOO', 'BOOBS', 'AT', 'AIB', 'AOA', 'EIA',
        ],
    })

    def test_seventeenth_word_stays_solved_and_hinted(self):
        state = json.dumps({
            'solved_indices': list(range(16)),
            'hint_counts': {'16': 3},
            'active': [3, 5, 6],
        })
        result = WordSaladChecker(self.DATA, state).check(
            json.dumps({'action': 'solve', 'path': [3, 6, 5]}), None,
        )
        self.assertEqual(result.status, 'Ok')
        saved = load_state(result.state)
        self.assertEqual(saved['solved_indices'], list(range(17)))
        self.assertEqual(saved['hint_counts'], {16: 3})
        self.assertEqual(saved['hints'], [16])


class WordSaladDigitsTests(SimpleTestCase):
    def test_digits_count_as_word_characters(self):
        self.assertEqual(mask_for_word('Ту-154', reveal_count=3), 'ТУ-1⬜⬜')
        self.assertEqual(length_label('Ту-154'), '(2-3)')

    def test_word_with_digits_is_solved_by_path(self):
        grid = '1 2 3 4\n8 7 6 5\n9 0 А Б\nЕ Д Г В'
        checker_data = serialize_task_data(grid, '1234567890АБВГДЕ')
        self.assertEqual(json.loads(checker_data)['grid'][:10], list('1234876590'))
        path = [0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12]
        result = WordSaladChecker(checker_data).check(
            json.dumps({'action': 'solve', 'path': path}), None,
        )
        self.assertEqual(result.status, 'Ok')


class AttemptPrettyTextTests(SimpleTestCase):
    def _attempt(self, task_type, text, **task_kwargs):
        return Attempt(
            task=Task(task_type=task_type, **task_kwargs),
            text=text,
            status='Wrong',
        )

    def test_word_salad_solve_shows_letters_from_path(self):
        attempt = self._attempt(
            'word_salad',
            json.dumps({'action': 'solve', 'path': [0, 1, 2, 3]}),
            checker_data=json.dumps(_puzzle(), ensure_ascii=False),
        )
        self.assertEqual(attempt.get_pretty_text(), 'ABCD')

    def test_word_salad_hint_shows_word_index(self):
        attempt = self._attempt(
            'word_salad',
            json.dumps({'action': 'hint', 'word_index': 0}),
        )
        self.assertEqual(attempt.get_pretty_text(), 'Подсказка слова 1')

    def test_unknown_task_type_returns_raw_text(self):
        attempt = self._attempt('not_a_real_type', 'hello')
        self.assertEqual(attempt.get_pretty_text(), 'hello')


class WordSaladThemeMigrationTests(TestCase):
    def test_moves_word_salad_text_to_theme_and_back(self):
        from importlib import import_module

        from django.apps import apps

        CheckerType.objects.get_or_create(pk='word_salad')
        salad = Task.objects.create(number='1', task_type='word_salad', text='Тема:  Города   России')
        legacy_title = Task.objects.create(number='1', task_type='word_salad', text='Салатик #3')
        ladder = Task.objects.create(number='1', task_type='raddle', text='Текст лесенки')

        migration = import_module('games.migrations.0294_task_theme')
        migration.move_word_salad_theme(apps, None)
        salad.refresh_from_db()
        legacy_title.refresh_from_db()
        ladder.refresh_from_db()
        self.assertEqual((salad.theme, salad.text), ('Города России', ''))
        self.assertEqual((legacy_title.theme, legacy_title.text), ('', ''))
        self.assertEqual((ladder.theme, ladder.text), ('', 'Текст лесенки'))

        migration.restore_word_salad_theme(apps, None)
        salad.refresh_from_db()
        self.assertEqual(salad.text, 'Города России')


# Armenian capitals Ա..Ֆ in alphabet order; the 5×5 board below is a snake of
# the first 25, so the one answer covers every cell.
_ARMENIAN = [chr(code) for code in range(0x0531, 0x0557)]


def _snake_path(side):
    path = []
    for row in range(side):
        cols = range(side) if row % 2 == 0 else range(side - 1, -1, -1)
        path.extend(row * side + col for col in cols)
    return path


def _armenian_5x5():
    path = _snake_path(5)
    grid = [''] * 25
    for position, cell in enumerate(path):
        grid[cell] = _ARMENIAN[position]
    return {'grid': grid, 'words': [''.join(_ARMENIAN[:25])]}, path


class WordSaladGridSizeAndAlphabetTests(SimpleTestCase):
    def test_five_by_five_armenian_grid_validates_and_solves(self):
        data, path = _armenian_5x5()
        checker_data = json.dumps(data, ensure_ascii=False)
        grid, words = validate_task_data(checker_data, '')
        self.assertEqual(len(grid), 25)
        self.assertEqual(load_state(None, 25)['active'], list(range(25)))
        checker = WordSaladChecker(checker_data, None)
        result = checker.check(json.dumps({'action': 'solve', 'path': path}), None)
        self.assertEqual(result.status, 'Ok')
        self.assertEqual(json.loads(result.state)['solved_indices'], [0])

    def test_five_by_five_rejects_a_jump_across_rows(self):
        data, _path5 = _armenian_5x5()
        checker = WordSaladChecker(json.dumps(data, ensure_ascii=False), None)
        # Cells 4 and 5 are row ends, adjacent on a 4-wide board but not on 5.
        result = checker.check(json.dumps({'action': 'solve', 'path': [4, 5]}), None)
        self.assertEqual(result.comment, 'Буквы не соседние')

    def test_five_by_five_ui_has_five_rows_of_five(self):
        data, _path5 = _armenian_5x5()
        ui = build_ui_context(data['grid'], data['words'])
        self.assertEqual(ui['grid_side'], 5)
        self.assertEqual([len(row) for row in ui['grid_rows']], [5] * 5)

    def test_grid_of_other_sizes_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_task_data(json.dumps({'grid': ['А'] * 20, 'words': ['АА']}), '')

    def test_armenian_letters_normalize_and_keep_ev_one_letter(self):
        from games.puzzles.salad.rules import normalize_word, parse_grid
        self.assertEqual(normalize_word('բարև'), 'ԲԱՐև')
        grid = parse_grid('Բ Ա Ր և ' + 'Ա ' * 12)
        self.assertEqual(len(grid), 16)
        self.assertEqual(grid[3], 'և')
        self.assertEqual(mask_for_word('Բարև', reveal_count=4), 'ԲԱՐև')


class WordSaladTaskPointsTests(SimpleTestCase):
    def test_task_points_multiply_score_and_maximum(self):
        from decimal import Decimal

        from games.puzzles.salad.puzzle import result_points, results_max_points, scale_points
        task = SimpleNamespace(
            checker_data=json.dumps({'grid': _puzzle()['grid'], 'words': ['ABCD', 'EFGH']}),
            get_points=lambda: Decimal('3'),
        )
        self.assertEqual(scale_points(task, Decimal('1.5')), Decimal('4.5'))
        self.assertEqual(results_max_points(task, 3.0), 6)
        state = json.dumps({'solved_indices': [0], 'hint_counts': {'1': 1}})
        info = SimpleNamespace(
            attempts=[SimpleNamespace(task=task, state=state)], get_sum_hint_penalty=lambda: 0,
        )
        self.assertEqual(result_points(info), Decimal('1.5'))
