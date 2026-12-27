"""Салатик: буквы, известные из алфавитного порядка ответов."""

import json
from datetime import timedelta
from itertools import combinations, product
from os.path import commonprefix
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    Game,
    GameTaskGroup,
    HTMLPage,
    Project,
    Task,
    TaskGroup,
)
from games.ops.workers.jobs.recheck import recheck_word_salad_task
from games.puzzles.salad import alphabet
from games.puzzles.salad.alphabet import known_letter_counts
from games.puzzles.salad.puzzle import merge_state
from games.puzzles.salad.rules import (
    build_ui_context,
    dump_state,
    known_letters,
    load_state,
    score_for_state,
    serialize_task_data,
)
from games.puzzles.salad.submission import WordSaladChecker
from games.site.views.game.attempt import check_attempt

GRID = list('КОТАРБУЗЛИСМЕНДЯ')
# По алфавиту: КОЛБА, КОМЕТА, КОТ, ЛИСА. Номера ответов — в порядке автора.
WORDS = ['КОТ', 'КОМЕТА', 'ЛИСА', 'КОЛБА']


def _task(**tags):
    return SimpleNamespace(
        tags=tags, answer='', checker_data=json.dumps({'grid': GRID, 'words': WORDS}),
    )


def _hint(state, index, task=None, number=None):
    checker = WordSaladChecker(_task().checker_data, dump_state(state))
    payload = {'action': 'hint', 'word_index': index}
    if number is not None:
        payload['hint_number'] = number
    return checker.check(json.dumps(payload), SimpleNamespace(task=task or _task()))


def _masks(state, **kwargs):
    return {word['original']: word['mask_html'] for word in build_ui_context(GRID, WORDS, state, **kwargs)['words']}


class KnownLetterCountsTests(SimpleTestCase):
    def test_neighbours_give_their_common_start(self):
        self.assertEqual(known_letter_counts(['КОЛБА', 'КОМЕТА', 'КОТ'], [5, 0, 3]), [5, 2, 3])
        self.assertEqual(known_letter_counts(['КОЛБА', 'КОМЕТА', 'ЛИСА'], [5, 0, 4]), [5, 0, 4])

    def test_only_letter_between_neighbours_is_known(self):
        self.assertEqual(known_letter_counts(['СКОРОСТЬ', 'СКОРПИОН', 'СКОС'], [8, 0, 4]), [8, 4, 4])

    def test_alphabet_edges(self):
        self.assertEqual(known_letter_counts(['АБАЖУР', 'АБАКАН'], [0, 6]), [1, 6])
        self.assertEqual(known_letter_counts(['ЯБЕДА', 'ЯГОДА'], [5, 0]), [5, 1])

    def test_unsolved_words_between_neighbours_and_opened_letters(self):
        self.assertEqual(known_letter_counts(['КОЛБА', 'КОМЕТА', 'КОРА', 'КОТ'], [5, 0, 0, 3]), [5, 2, 2, 3])
        self.assertEqual(known_letter_counts(['КИТ', 'КОМЕТА', 'КОТ'], [1, 0, 3]), [1, 1, 3])

    def test_nothing_is_known_at_the_start(self):
        self.assertEqual(known_letter_counts(['КОЛБА', 'КОМЕТА', 'КОТ'], [0, 0, 0]), [0, 0, 0])
        self.assertEqual(known_letter_counts([], []), [])

    def test_matches_exhaustive_search(self):
        """Маленький алфавит: сверка с перебором всех списков по порядку."""
        with patch.object(alphabet, '_SCRIPTS', ('ABC',)):
            pool = [''.join(chars) for size in (1, 2, 3) for chars in product('ABC', repeat=size)]
            by_length = {}
            for triple in combinations(sorted(pool), 3):
                by_length.setdefault(tuple(map(len, triple)), []).append(triple)
            for triples in by_length.values():
                for words in triples[::23]:
                    if set(''.join(words)) != set('ABC'):
                        continue
                    for revealed in product(*(range(len(word) + 1) for word in words)):
                        fits = [
                            other for other in triples
                            if all(o[:n] == w[:n] for o, w, n in zip(other, words, revealed))
                        ]
                        expected = [len(commonprefix(column)) for column in zip(*fits)]
                        self.assertEqual(
                            known_letter_counts(list(words), list(revealed)), expected, (words, revealed),
                        )


    def test_contract_shared_with_the_page(self):
        contract = Path(settings.BASE_DIR) / 'contracts' / 'word_salad_known_letters.json'
        for case in json.loads(contract.read_text(encoding='utf-8')):
            self.assertEqual(known_letter_counts(case['words'], case['revealed']), case['known'], case)


class SaladKnownLettersTests(SimpleTestCase):
    def test_free_letters_are_marked_and_paid_are_not(self):
        def marked(state):
            words = {word['original']: word for word in build_ui_context(GRID, WORDS, state)['words']}
            return [cell['is_known'] for cell in words['КОМЕТА']['mask_cells']]

        neighbours = {'solved_indices': [0, 3]}
        self.assertEqual(marked(neighbours), [True, True, False, False, False, False])
        paid = load_state(_hint(neighbours, 1).state)
        self.assertEqual(marked(paid), [True, True, False, False, False, False])
        self.assertEqual(marked({'solved_indices': [0, 3], 'hint_counts': {'1': 1}}), [False, True] + [False] * 4)

    def test_board_shows_known_letters_for_free(self):
        state = {'solved_indices': [0, 3]}
        ui = {word['original']: word for word in build_ui_context(GRID, WORDS, state)['words']}
        comet = ui['КОМЕТА']
        self.assertEqual(comet['mask_html'], 'КО⬜⬜⬜⬜')
        self.assertEqual((comet['hint_count'], comet['is_hinted']), (0, False))
        self.assertEqual((comet['next_hint_number'], comet['next_hint_letter']), (1, 3))
        self.assertEqual(ui['ЛИСА']['mask_html'], '⬜⬜⬜⬜')

    def test_author_order_gives_nothing_away(self):
        state = {'solved_indices': [0, 3]}
        self.assertEqual(_masks(state, keep_order=True)['КОМЕТА'], '⬜' * 6)
        result = _hint(state, 1, task=_task(words_unordered=True))
        self.assertEqual(load_state(result.state)['hint_reveals'], {1: 1})

    def test_hint_opens_first_unknown_letter_and_costs_one(self):
        result = _hint({'solved_indices': [0, 3]}, 1, number=1)
        state = load_state(result.state)
        self.assertEqual((state['hint_counts'], state['hint_reveals']), ({1: 1}, {1: 3}))
        self.assertEqual(_masks(state)['КОМЕТА'], 'КОМ⬜⬜⬜')
        self.assertEqual(str(score_for_state(state)), '1.5')
        state = load_state(_hint(state, 1, number=2).state)
        self.assertEqual((state['hint_counts'], state['hint_reveals']), ({1: 2}, {1: 4}))

    def test_early_hint_opens_nothing_extra_later(self):
        state = load_state(_hint({}, 1).state)
        self.assertEqual(_masks(state)['КОМЕТА'], 'К⬜⬜⬜⬜⬜')
        state['solved_indices'] = [0, 3]
        self.assertEqual(_masks(state)['КОМЕТА'], 'КО⬜⬜⬜⬜')

    def test_state_without_reveals_opens_a_letter_per_hint(self):
        self.assertEqual(known_letters(WORDS, {'hint_counts': {'2': 2}})[2], 2)

    def test_merge_keeps_the_further_letter(self):
        merged = merge_state(
            _task(),
            json.dumps({'hint_counts': {'1': 1}, 'hint_reveals': {'1': 3}}),
            json.dumps({'hint_counts': {'1': 2}}),
        )
        state = load_state(merged)
        self.assertEqual((state['hint_counts'], state['hint_reveals']), ({1: 2}, {1: 3}))


class SaladRecheckKeepsLettersTests(TestCase):
    """Перепроверка после правки ответов не отбирает купленные буквы."""

    def test_answer_moved_out_of_the_list(self):
        grid = list('ABCDEFGHIJKLMNOP')
        Project.objects.get_or_create(pk='sections', defaults={'name': 'sections'})
        for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
        CheckerType.objects.get_or_create(pk='word_salad')
        now = timezone.now()
        game = Game.objects.create(
            id='salad-letters', name='Letters', author='a', project_id='sections', is_ready=True,
        )
        task_group = TaskGroup.objects.create(label='g', view='default')
        GameTaskGroup.objects.create(game=game, task_group=task_group, number=1, name='S')
        task = Task.objects.create(
            task_group=task_group, number='1', task_type='word_salad', points=1,
            checker=CheckerType.objects.get(pk='word_salad'),
            checker_data=serialize_task_data(grid, ['ABC', 'ABEF', 'ABF']),
        )
        moves = [
            {'action': 'solve', 'path': [0, 1, 2]},
            {'action': 'solve', 'path': [0, 1, 5]},
            {'action': 'hint', 'word_index': 1, 'hint_number': 1},
        ]
        for step, move in enumerate(moves):
            check_attempt(Attempt(
                task=task, anon_key='letters', game=game, text=json.dumps(move),
                time=now + timedelta(seconds=step),
            ))
        row = ChainTaskState.objects.get(task=task, anon_key='letters', game_mode='general')
        self.assertEqual(load_state(row.state)['hint_reveals'], {1: 3})

        task.checker_data = serialize_task_data(grid, ['ABC', 'ABEF'], ['ABF'])
        task.save()
        with patch('games.ops.workers.jobs.recheck.track_actor_task_change'):
            recheck_word_salad_task(task, game=game, notify=False)
        row.refresh_from_db()
        state = load_state(row.state)
        self.assertEqual((state['hint_counts'], state['hint_reveals']), ({1: 1}, {1: 3}))
