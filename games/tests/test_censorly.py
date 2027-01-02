"""Tests for Цензурки engine and staff access."""

from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings

from games.models import (
    Attempt,
    BugReport,
    ChainTaskState,
    CheckerType,
    DailySolveTiming,
    Game,
    GameTaskGroup,
    PlayerCompletedGame,
    Profile,
    Project,
    RandomCensorlyGame,
    Task,
    TaskGroup,
)
from games.ops.analytics.events import game_instance_id_for_task_group
from games.puzzles.censorly.article.redact import build_public_view, lemmas_matching_guess
from games.puzzles.censorly.ids import CENSORLY_GAME_ID, CENSORLY_TAGS_KEY, CENSORLY_TASK_TYPE
from games.puzzles.censorly.play import (
    apply_guess,
    apply_hint,
    get_play_state,
    hub_progress_for_actor,
    puzzle_from_task,
    reset_progress,
)
from games.puzzles.censorly.text.normalize import lemma_of, normalize_surface
from games.puzzles.censorly.text.stopwords import is_stop_word
from games.puzzles.censorly.text.tokenize import build_puzzle_payload, title_content_lemmas
from games.results.share import format_elapsed
from games.sections.placement_share import allocate_share_hash

_CENSORLY_TESTDATA = Path(__file__).resolve().parent / 'censorly_testdata'


def _load_censorly_testdata(name: str) -> str:
    return (_CENSORLY_TESTDATA / name).read_text(encoding='utf-8')


def _make_puzzle_task(*, title='Москва', body='Москва — столица России. В Москве живут люди.'):
    Project.objects.get_or_create(id='sections')
    CheckerType.objects.get_or_create(id='censorly')
    project = Project.objects.get(id='sections')
    game, _ = Game.objects.update_or_create(
        id=CENSORLY_GAME_ID,
        defaults={
            'name': 'Цензурки',
            'outside_name': 'Цензурки',
            'theme': 'test',
            'project': project,
            'author': 'test',
            'is_ready': False,
            'is_playable': True,
            'is_tournament': False,
            'rules': None,
            'tournament_rules': None,
            'general_rules': None,
            'section_default_rules': None,
        },
    )
    puzzle = build_puzzle_payload(wiki_title=title, body_text=body, wiki_pageid=1)
    checker = CheckerType.objects.get(pk='censorly')
    tg = TaskGroup.objects.create(label='censorly:test', checker=checker, points=1)
    task = Task.objects.create(
        task_group=tg,
        number='1',
        task_type=CENSORLY_TASK_TYPE,
        checker=checker,
        answer=title,
        tags={CENSORLY_TAGS_KEY: puzzle},
        points=1,
    )
    share_hash = allocate_share_hash()
    RandomCensorlyGame.objects.create(
        wiki_title=title,
        share_hash=share_hash,
        task_group=tg,
    )
    GameTaskGroup.objects.create(
        game=game,
        task_group=tg,
        number=share_hash,
        name=f'Цензурка: {title}',
        share_hash=share_hash,
    )
    return game, task, share_hash, puzzle


class CensorlySymbolTokenTests(SimpleTestCase):
    def test_structural_symbols_are_visible_but_pictograms_stay_masked(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = [
            token for token in tokenize_text('+ = − № $ € ₽ < > ^ © ™ ♄ ♕')
            if token['kind'] != 'space'
        ]
        self.assertEqual(
            [(token['surface'], token['kind']) for token in tokens],
            [
                ('+', 'punct'), ('=', 'punct'), ('−', 'punct'),
                ('№', 'punct'), ('$', 'punct'), ('€', 'punct'),
                ('₽', 'punct'), ('<', 'punct'), ('>', 'punct'),
                ('^', 'punct'), ('©', 'punct'), ('™', 'punct'),
                ('♄', 'symbol'), ('♕', 'symbol'),
            ],
        )
        payload = build_puzzle_payload(
            wiki_title='Знаки', body_text='+23 pH = 4,5 дом № 252 $100 ♄ ♕',
        )
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        visible = ''.join(
            token.get('text', '') for token in view['body_tokens'] if token['revealed']
        )
        self.assertIn('+', visible)
        self.assertIn('=', visible)
        self.assertIn('№', visible)
        self.assertIn('$', visible)
        self.assertNotIn('♄', visible)
        self.assertNotIn('♕', visible)

    def test_degree_and_punctuation_stay_visible_next_to_masked_tokens(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('(примерно 45°), ♕), (×)')
        self.assertEqual(
            [(token['surface'], token['kind']) for token in tokens],
            [
                ('(', 'punct'), ('примерно', 'content'), (' ', 'space'),
                ('45', 'content'), ('°', 'punct'), ('),', 'punct'),
                (' ', 'space'), ('♕', 'symbol'), ('),', 'punct'),
                (' ', 'space'), ('(', 'punct'), ('×', 'stop'), (')', 'punct'),
            ],
        )
        payload = build_puzzle_payload(wiki_title='Немецкая овчарка', body_text='(примерно 45°),')
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        visible = [token['text'] for token in view['body_tokens'] if token['revealed']]
        self.assertEqual(visible, ['(', ' ', '°', '),'])

    def test_chess_symbols_are_masked_but_math_service_symbols_stay_visible(self):
        from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION
        from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload, tokenize_text

        tokens = [
            token for token in tokenize_text('♕ ♛ ∑ → ± √')
            if token['kind'] != 'space'
        ]
        self.assertEqual(
            [(token['kind'], token['surface']) for token in tokens],
            [
                ('symbol', '♕'), ('symbol', '♛'),
                ('stop', '∑'), ('stop', '→'), ('stop', '±'), ('stop', '√'),
            ],
        )

        payload = build_puzzle_payload(wiki_title='Фигуры', body_text='♕ ♛ ∑ → ± √')
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        symbols = [token for token in view['body_tokens'] if token['kind'] == 'symbol']
        math = [token for token in view['body_tokens'] if token['kind'] == 'stop']
        self.assertEqual(len(symbols), 2)
        self.assertTrue(all(not token['revealed'] and 'text' not in token for token in symbols))
        self.assertEqual([token['text'] for token in math], ['∑', '→', '±', '√'])

        from games.puzzles.censorly.article.redact import unsolved_share_runs
        _title, lead = unsolved_share_runs(payload)
        self.assertEqual(
            [run['length'] for run in lead if run.get('kind') == 'mask'],
            [1, 1],
        )
        self.assertNotIn('♕', json.dumps(lead, ensure_ascii=False))
        self.assertNotIn('♛', json.dumps(lead, ensure_ascii=False))
        self.assertIn('∑', json.dumps(lead, ensure_ascii=False))

        refreshed = resolve_puzzle_payload({
            'wiki_title': 'Фигуры',
            'body_text': '♕',
            'splitter_version': CENSORLY_SPLITTER_VERSION - 1,
        })
        self.assertEqual(refreshed['body_tokens'][0]['kind'], 'symbol')


class CensorlyEngineTests(TestCase):
    def test_guess_response_compacts_unchanged_article(self):
        from games.site.views.daily.censorly import _compact_play_response

        result = {
            'status': 'hit',
            'title_tokens': [{'id': 1, 'revealed': False}],
            'body_tokens': [
                {'id': 2, 'revealed': True, 'text': 'слово'},
                {'id': 3, 'revealed': False},
            ],
            'newly_revealed': [2],
            'guesses': [{'word': 'слово', 'token_ids': [2]}],
        }
        compact = _compact_play_response(result)
        self.assertNotIn('title_tokens', compact)
        self.assertNotIn('body_tokens', compact)
        self.assertEqual(compact['state_delta']['token_updates'], [result['body_tokens'][0]])
        self.assertEqual(_compact_play_response({'status': 'won'}), {'status': 'won'})
        error = {'status': 'error', 'error': 'Нечего открывать'}
        self.assertEqual(_compact_play_response(error), error)

    def test_hub_progress_reports_partial_and_solved_states(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Кот', body='Кот сидит у окна.',
        )
        ChainTaskState.objects.create(
            task=task, game=game, anon_key='censorly-hub',
            game_mode='general',
            state=json.dumps({'guesses': [{'word': 'дом', 'hits': 0}], 'won': False}),
        )
        partial = hub_progress_for_actor(
            game=game, numbers_and_tasks=[(3, task)], anon_key='censorly-hub',
        )
        self.assertEqual(partial[3]['row_class'], 'new-task--partial')
        self.assertFalse(partial[3]['is_solved'])

        state = ChainTaskState.objects.get(task=task, game=game, anon_key='censorly-hub')
        state.state = json.dumps({
            'guesses': [{'word': 'кот', 'hits': 1}],
            'revealed_lemmas': ['кот'],
            'won': True,
        })
        state.save(update_fields=['state'])
        solved = hub_progress_for_actor(
            game=game, numbers_and_tasks=[(3, task)], anon_key='censorly-hub',
        )
        self.assertEqual(solved[3]['row_class'], 'new-task--solved')
        self.assertTrue(solved[3]['is_solved'])

    def test_hub_progress_loads_articles_only_for_legacy_states(self):
        game, task, _hash, _puzzle = _make_puzzle_task(
            title='Кот', body='Кот сидит у окна.',
        )
        _game2, untouched, _hash2, _puzzle2 = _make_puzzle_task(
            title='Дом', body='Дом стоит.',
        )
        ChainTaskState.objects.create(
            task=task, game=game, anon_key='censorly-legacy',
            game_mode='general',
            state=json.dumps({
                'guesses': [{'word': 'кот', 'hits': 1}],
                'revealed_lemmas': ['кот'],
            }),
        )
        with patch(
            'games.puzzles.censorly.play.puzzle_from_task',
            wraps=puzzle_from_task,
        ) as load:
            progress = hub_progress_for_actor(
                game=game,
                numbers_and_tasks=[(3, task), (4, untouched)],
                anon_key='censorly-legacy',
            )
        self.assertTrue(progress[3]['is_solved'])
        self.assertNotIn(4, progress)
        self.assertEqual([call.args[0].pk for call in load.call_args_list], [task.pk])

    def test_reset_progress_returns_deleted_attempts_atomically(self):
        game, task, _hash, _puzzle = _make_puzzle_task()
        Attempt.manager.create(
            task=task, game=game, anon_key='censorly-reset', text='one',
            status='Ok', points=1,
        )
        ChainTaskState.objects.create(
            task=task, game=game, anon_key='censorly-reset',
            game_mode='general', state='{}',
        )

        with patch(
            'games.daily.completion.targeted_completion_reconciliation.reconcile_task_group_actors',
        ) as reconcile:
            deleted = reset_progress(game=game, task=task, anon_key='censorly-reset')

        self.assertEqual(deleted, 1)
        self.assertFalse(Attempt.manager.filter(task=task).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=task).exists())
        reconcile.assert_called_once_with(
            game_id=game.pk,
            task_group_id=task.task_group_id,
            actor_keys={(None, None, 'censorly-reset')},
        )

    def test_stopwords_and_tokenize(self):
        self.assertTrue(is_stop_word('в'))
        self.assertTrue(is_stop_word('И'))
        self.assertTrue(is_stop_word('что'))
        self.assertTrue(is_stop_word('чтобы'))
        self.assertTrue(is_stop_word('то'))
        self.assertFalse(is_stop_word('Москва'))
        for pronoun in ('нем', 'нём', 'он', 'него', 'себя', 'этот', 'кто', 'чьё', 'все', 'это'):
            self.assertFalse(is_stop_word(pronoun), pronoun)
        payload = build_puzzle_payload(
            wiki_title='Москва',
            body_text='В городе Москва живут кошки.',
        )
        kinds = [t['kind'] for t in payload['body_tokens'] if t['kind'] != 'space']
        self.assertIn('stop', kinds)
        self.assertIn('content', kinds)
        self.assertEqual(title_content_lemmas(payload), {lemma_of('Москва')})

    def test_redact_hides_content(self):
        payload = build_puzzle_payload(
            wiki_title='Кот',
            body_text='Кот и собака.',
        )
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        title = view['title_tokens']
        content = [t for t in title if t['kind'] == 'content']
        self.assertTrue(content)
        self.assertFalse(content[0]['revealed'])
        self.assertIn('length', content[0])
        self.assertNotIn('text', content[0])
        self.assertNotIn('lemma', content[0])

        view2 = build_public_view(
            payload,
            revealed_lemmas={lemma_of('кот')},
            last_lemma=lemma_of('кот'),
            won=False,
        )
        content2 = [t for t in view2['title_tokens'] if t['kind'] == 'content'][0]
        self.assertTrue(content2['revealed'])
        self.assertTrue(content2['just_revealed'])

    def test_lemma_match_opens_forms(self):
        payload = build_puzzle_payload(
            wiki_title='Москва',
            body_text='Москва и Москве и Москвы.',
        )
        lemma = lemma_of('Москва')
        matched = lemmas_matching_guess(payload, lemma, normalize_surface('москве'))
        self.assertIn(lemma, matched)

    def test_yura_opens_yuryevich(self):
        from games.puzzles.censorly.lexical.semantics import explain

        self.assertEqual(explain('Юра', 'Юрьевич'), 'proper')

    def test_guess_round_trip_to_win(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Кот',
            body='Кот сидит на окне. Коты любят сон.',
        )
        user = User.objects.create_user('cz_player', password='x')
        miss = apply_guess(game=game, task=task, word='собака', user=user)
        self.assertEqual(miss['status'], 'miss')
        self.assertFalse(miss['won'])

        hit = apply_guess(game=game, task=task, word='коты', user=user)
        self.assertEqual(hit['status'], 'won')
        self.assertTrue(hit['won'])
        self.assertGreater(hit['hits'], 0)
        self.assertEqual(hit.get('wiki_title'), 'Кот')

        state = get_play_state(game=game, task=task, user=user)
        self.assertTrue(state['won'])
        title_content = [t for t in state['title_tokens'] if t['kind'] == 'content']
        self.assertTrue(all(t['revealed'] for t in title_content))

    def test_guess_ignores_autocorrect_punctuation(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Кот',
            body='Кот сидит на окне. Собака спит.',
        )
        user = User.objects.create_user('cz_punct', password='x')
        hit = apply_guess(game=game, task=task, word='«Собака.» ', user=user)
        self.assertEqual(hit['status'], 'hit')
        self.assertEqual(hit['guess_word'], 'собака')

        hyphen = apply_guess(game=game, task=task, word='кот-воркот', user=user)
        self.assertEqual(hyphen['status'], 'invalid')
        self.assertIn('дефис', hyphen['error'])

    def test_typed_index_and_letterlike_symbols_guess_their_letters(self):
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START

        game, task, _hash, puzzle = _make_puzzle_task(
            title='Кот',
            body=f'Кот считает:\n{FORMULA_START}aₖ + ℙ{FORMULA_END}\n\nКонец.',
        )
        user = User.objects.create_user('cz_scripts', password='x')
        for typed, letter in (('ₖ', 'ₖ'), ('ℙ', 'ℙ')):
            with self.subTest(typed=typed):
                hit = apply_guess(game=game, task=task, word=typed, user=user)
                self.assertEqual(hit['status'], 'hit')
                opened = {tok['text'] for tok in hit['body_tokens'] if tok.get('guessed')}
                self.assertIn(letter, opened)

    def test_ibn_stays_masked_until_guessed(self):

        game, task, _hash, puzzle = _make_puzzle_task(
            title='Ибн Сина',
            body='Сабит ибн Курра. ИБН.',
        )
        user = User.objects.create_user('cz_ibn', password='x')
        initial = get_play_state(game=game, task=task, user=user)
        result = apply_guess(game=game, task=task, word='ибн', user=user)

        self.assertEqual(result['status'], 'hit')
        self.assertEqual(result['attempts'], 1)
        for section in ('title_tokens', 'body_tokens'):
            for token in puzzle[section]:
                if normalize_surface(token['surface']) != 'ибн':
                    continue
                with self.subTest(section=section, surface=token['surface']):
                    before = next(t for t in initial[section] if t['id'] == token['id'])
                    self.assertFalse(before['revealed'])
                    self.assertNotIn('text', before)
                    after = next(t for t in result[section] if t['id'] == token['id'])
                    self.assertTrue(after['revealed'])
                    self.assertEqual(after['text'], token['surface'])

    def test_selected_particles_stay_masked_until_guessed(self):

        user = User.objects.create_user('cz_hidden_particles', password='x')
        for word in ('бин', 'дель', 'ле', 'эль', 'ин', 'герне', 'мол', 'ка', 'ок', 'окей'):
            with self.subTest(word=word):
                game, task, _hash, _puzzle = _make_puzzle_task(
                    title=f'Корзина {word}',
                    body=f'{word} {word.title()} {word.upper()}',
                )
                initial = get_play_state(game=game, task=task, user=user)
                content = [t for t in initial['body_tokens'] if t['kind'] == 'content']
                self.assertEqual(len(content), 3)
                for token in content:
                    self.assertFalse(token['revealed'])
                    self.assertNotIn('text', token)

                result = apply_guess(game=game, task=task, word=word, user=user)

                self.assertEqual(result['status'], 'hit')
                self.assertEqual(result['attempts'], 1)
                opened = [t for t in result['body_tokens'] if t['kind'] == 'content']
                self.assertTrue(all(t['revealed'] for t in opened))
                self.assertEqual([t['text'] for t in opened], [word, word.title(), word.upper()])

    def test_initially_open_stop_word_is_rejected_without_attempt(self):
        game, task, _hash, _puzzle = _make_puzzle_task(
            title='Кот',
            body='Кот и собака живут в доме.',
        )
        user = User.objects.create_user('cz_stop_word', password='x')

        for word in ('И', 'в', 'или'):
            result = apply_guess(game=game, task=task, word=word, user=user)
            self.assertEqual(result['status'], 'initially_open')
            self.assertEqual(result['guess_word'], word.lower())
            self.assertEqual(result['error'], 'Это слово уже открыто изначально')
            self.assertEqual(result['attempts'], 0)
        self.assertFalse(Attempt.manager.filter(task=task, user=user).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=task, user=user).exists())

    def test_uppercase_po_can_be_guessed_despite_lowercase_preposition(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='ПО',
            body='ПО и по.',
        )
        # The acronym is an exact, closed reading; the lowercase preposition
        # stays visible and must not reject the same input before matching.
        user = User.objects.create_user('cz_po_acronym', password='x')

        result = apply_guess(game=game, task=task, word='по', user=user)

        self.assertEqual(result['status'], 'won')
        self.assertGreaterEqual(result['hits'], 1)
        self.assertEqual(result['attempts'], 1)

    def test_open_word_reaching_a_closed_context_token_is_matched(self):
        # Complaint 496: «нашей» was refused as an open word, so the «н» of
        # «н. э.» (read as наш) could never open.
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Социализм',
            body='Социализм возник не в V веке до н. э., а позже. Наш век иной.',
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        era_ids = {t['id'] for t in tokens if t['surface'] == 'н'}
        self.assertEqual(len(era_ids), 1)

        user = User.objects.create_user('cz_n_era', password='x')
        result = apply_guess(game=game, task=task, word='Нашей', user=user)
        self.assertIn(result['status'], {'hit', 'won'})
        # The visible «Наш» shares the lemma; it was open from the start.
        self.assertLessEqual(era_ids, set(result['guesses'][-1]['token_ids']))
        # Without such a token the open word is still refused.
        other_game, other_task, _h, _p = _make_puzzle_task(title='Кот', body='Наш кот живёт в доме.')
        result = apply_guess(game=other_game, task=other_task, word='нашей', user=user)
        self.assertEqual(result['status'], 'initially_open')

    def test_open_preposition_pered_opens_peredniy(self):
        # Complaint 512 (Парус): «Перед» was refused as an open word, so it
        # could not open «Переднюю». «перед» stays open from the start.
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Парус',
            body='Переднюю шкаторину крепят к мачте. Перед подъёмом паруса проверяют снасти.',
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        front_ids = {t['id'] for t in tokens if t['surface'] == 'Переднюю'}
        pered = [t for t in tokens if t['surface'] == 'Перед']
        self.assertEqual(len(front_ids), 1)
        self.assertTrue(all(t.get('initially_open', True) for t in pered))

        user = User.objects.create_user('cz_pered', password='x')
        result = apply_guess(game=game, task=task, word='Перед', user=user)
        self.assertIn(result['status'], {'hit', 'won'})
        self.assertLessEqual(front_ids, set(result['guesses'][-1]['token_ids']))
        # One way: передний does not open the preposition, and without a
        # передний token the open word is still refused.
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        self.assertNotIn('перед', matching_lemmas(tokenize_text('Перед боем.'), 'передний'))
        other_game, other_task, _h, _p = _make_puzzle_task(title='Кот', body='Перед домом сидит кот.')
        result = apply_guess(game=other_game, task=other_task, word='перед', user=user)
        self.assertEqual(result['status'], 'initially_open')

    def test_open_comparative_nizhe_opens_nizkiy(self):
        # Complaint 525 (Бензин): «ниже» was refused as an open word, so it
        # could not open «низкое». «ниже» stays open from the start.
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Бензин',
            body='Октановое число ниже нормы. Низкое качество топлива вредит мотору.',
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        low_ids = {t['id'] for t in tokens if t['surface'] == 'Низкое'}
        self.assertEqual(len(low_ids), 1)

        user = User.objects.create_user('cz_nizhe', password='x')
        result = apply_guess(game=game, task=task, word='ниже', user=user)
        self.assertIn(result['status'], {'hit', 'won'})
        self.assertLessEqual(low_ids, set(result['guesses'][-1]['token_ids']))
        # Without a низкий token the open word is still refused.
        other_game, other_task, _h, _p = _make_puzzle_task(title='Кот', body='Кот сидит ниже стола.')
        result = apply_guess(game=other_game, task=other_task, word='ниже', user=user)
        self.assertEqual(result['status'], 'initially_open')

    def test_duck_is_not_the_weft_thread(self):
        # Complaint 516 (Дональд Дак): «утке» also reads as уток (the weft of
        # a fabric), so «ткань» opened the duck.
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Дональд — утка. Он подарил утке шарф из ткани.')
        self.assertNotIn('утка', matching_lemmas(tokens, 'ткань'))
        self.assertNotIn('утка', matching_lemmas(tokens, 'ткать'))
        self.assertIn('утка', matching_lemmas(tokens, 'утки'))
        self.assertIn('ткань', matching_lemmas(tokens, 'ткать'))

    def test_capitalized_li_is_a_closed_name_not_the_particle(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Ли Чжэ Мён',
            body='Ли Чжэ Мён стал президентом. Знает ли он об этом?',
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        name = [t for t in tokens if t['surface'] == 'Ли']
        particle = [t for t in tokens if t['surface'] == 'ли']
        self.assertEqual({t['kind'] for t in name}, {'content'})
        self.assertFalse(any(t.get('initially_open', True) for t in name))
        self.assertEqual({t['kind'] for t in particle}, {'stop'})

        user = User.objects.create_user('cz_li_name', password='x')
        result = apply_guess(game=game, task=task, word='Ли', user=user)

        self.assertIn(result['status'], {'hit', 'won'})
        self.assertGreaterEqual(result['hits'], 2)
        self.assertEqual(result['attempts'], 1)

    @override_settings(CENSORLY_OPEN_PRONOUNS=True)
    def test_tom_is_a_closed_noun_outside_a_prepositional_phrase(self):
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Собрание сочинений',
            body=(
                'Первый том вышел в 1890 году. В том же году, '
                'в одном и том же издательстве, вышел и второй том.'
            ),
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        tom = [t for t in tokens if t['surface'].lower() == 'том']
        self.assertEqual(
            [t.get('initially_open', True) for t in tom],
            [False, True, True, False],
        )

        user = User.objects.create_user('cz_tom_volume', password='x')
        volume_ids = {t['id'] for t in tom if t.get('initially_open') is False}
        pronoun = apply_guess(game=game, task=task, word='тот', user=user)
        self.assertEqual(pronoun['status'], 'initially_open')
        result = apply_guess(game=game, task=task, word='тома', user=user)
        self.assertIn(result['status'], {'hit', 'won'})
        self.assertEqual(set(result['guesses'][-1]['token_ids']), volume_ids)

    @override_settings(CENSORLY_OPEN_PRONOUNS=True)
    def test_tom_as_a_guess_is_the_volume(self):
        # Complaint #258: «том» was refused as the open pronoun «тот» although
        # the article had only «томах».
        game, task, _hash, puzzle = _make_puzzle_task(
            title='Собрание сочинений',
            body='Собрание сочинений вышло в двух томах.',
        )
        tokens = puzzle['title_tokens'] + puzzle['body_tokens']
        volume_ids = {t['id'] for t in tokens if t['surface'] == 'томах'}

        user = User.objects.create_user('cz_tom_guess', password='x')
        result = apply_guess(game=game, task=task, word='том', user=user)
        self.assertIn(result['status'], {'hit', 'won'})
        self.assertEqual(set(result['guesses'][-1]['token_ids']), volume_ids)
        for pronoun in ('тот', 'того', 'его'):
            result = apply_guess(game=game, task=task, word=pronoun, user=user)
            self.assertEqual(result['status'], 'initially_open', pronoun)


class CensorlyAccessTests(TestCase):
    def setUp(self):
        self.game, self.task, self.share_hash, self.puzzle = _make_puzzle_task()
        # Soft-launch gate ignores is_ready; production migration sets ready=True.
        self.game.is_ready = True
        self.game.save(update_fields=['is_ready'])
        self.staff = User.objects.create_user('cz_staff', password='x', is_staff=True)
        self.plain = User.objects.create_user('cz_plain', password='x', is_staff=False)
        self.client = Client()

    def test_word_match_report_requires_open_target_and_stores_diagnostic(self):
        self.client.force_login(self.staff)
        opened = apply_guess(
            game=self.game, task=self.task, word='столица', user=self.staff,
        )
        self.assertEqual(opened['status'], 'hit')
        state = get_play_state(game=self.game, task=self.task, user=self.staff)
        target = next(
            token for token in state['body_tokens']
            if token.get('revealed') and token.get('lemma') == 'столица'
        )
        with patch('games.ops.telegram.bot.alerts.publish_admin_alert', return_value=True) as publish, \
                patch('games.ops.telegram.signals.notify_new_bug_report') as notify, \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f'/censorly/word-report/{self.task.id}/',
                data=json.dumps({
                    'reason': 'FALSE_POSITIVE',
                    'target_surface': target['text'],
                    'token_id': target['id'],
                    'other_word': 'столица',
                    'comment': 'Проверка пользовательского report flow',
                    'game_id': CENSORLY_GAME_ID,
                }),
                content_type='application/json',
                HTTP_X_INTEROVES_GAME=CENSORLY_GAME_ID,
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        report = BugReport.objects.get(pk=response.json()['report_id'])
        self.assertEqual(report.report_type, BugReport.REPORT_TYPE_CENSORLY_WORD_MATCH)
        self.assertEqual(report.metadata['reason'], 'FALSE_POSITIVE')
        self.assertEqual(report.metadata['target_surface'], target['text'])
        # The worker fills the diagnostic in and notifies the admin chat.
        self.assertEqual(report.metadata['diagnostic'], {'status': 'pending'})
        publish.assert_called_once()
        self.assertEqual(publish.call_args.kwargs['payload'], {'report_id': report.pk})
        notify.assert_not_called()

    @override_settings(CENSORLY_OPEN_PRONOUNS=True)
    def test_word_match_report_on_a_word_open_from_the_start_needs_no_guess(self):
        game, task, _share_hash, _puzzle = _make_puzzle_task(
            title='Казань', body='Казань — столица Татарстана. В том городе живут люди.',
        )
        game.is_ready = True
        game.save(update_fields=['is_ready'])
        self.client.force_login(self.staff)
        state = get_play_state(game=game, task=task, user=self.staff)
        target = next(token for token in state['body_tokens'] if token.get('open_at_start'))
        self.assertTrue(target['revealed'])
        self.assertNotIn('guessed', target)

        def post(reason, other_word=''):
            return self.client.post(
                f'/censorly/word-report/{task.id}/',
                data=json.dumps({
                    'reason': reason,
                    'target_surface': target['text'],
                    'token_id': target['id'],
                    'other_word': other_word,
                    'game_id': CENSORLY_GAME_ID,
                }),
                content_type='application/json',
                HTTP_X_INTEROVES_GAME=CENSORLY_GAME_ID,
            )

        self.assertEqual(post('FALSE_NEGATIVE', 'столица').status_code, 400)
        with patch('games.ops.telegram.signals.notify_new_bug_report'), \
                self.captureOnCommitCallbacks(execute=True):
            response = post('FALSE_POSITIVE', 'тьмы')
        self.assertEqual(response.status_code, 200, response.content)
        report = BugReport.objects.get(pk=response.json()['report_id'])
        # The typed word did not open it, so it is not stored as the opener.
        self.assertEqual(report.metadata['other_word'], '')
        self.assertTrue(report.metadata['open_at_start'])
        self.assertIsNone(report.metadata['diagnostic'])
        self.assertIn('Открыто с начала игры', report.text)

    def test_word_match_report_rejects_closed_target_and_missing_other_word(self):
        self.client.force_login(self.staff)
        state = get_play_state(game=self.game, task=self.task, user=self.staff)
        target = next(token for token in state['body_tokens'] if not token.get('revealed'))
        response = self.client.post(
            f'/censorly/word-report/{self.task.id}/',
            data=json.dumps({
                'reason': 'FALSE_NEGATIVE',
                'target_surface': target.get('text') or 'скрытое',
                'token_id': target['id'],
                'game_id': CENSORLY_GAME_ID,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAME=CENSORLY_GAME_ID,
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BugReport.objects.filter(report_type=BugReport.REPORT_TYPE_CENSORLY_WORD_MATCH).exists())

    def test_plain_user_gets_public_random_page(self):
        url = f'/censorly/r/{self.share_hash}/'
        self.client.force_login(self.plain)
        with patch('games.daily.activity.active_days', return_value=1):
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Случайная игра')
        self.assertContains(resp, '/subscription/')

    def test_newcomer_is_not_shown_the_locked_random_button(self):
        self.client.force_login(self.plain)
        with patch('games.daily.activity.active_days', return_value=0):
            resp = self.client.get(f'/censorly/r/{self.share_hash}/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'Случайная игра')
        # The game's input is where «Играть» in the rules leads.
        self.assertContains(resp, 'data-first-move')

    def test_staff_can_play_and_guess(self):
        self.client.force_login(self.staff)
        tags = dict(self.task.tags)
        payload = dict(tags[CENSORLY_TAGS_KEY])
        payload['fetched_at'] = '2026-10-05T01:30:00+00:00'
        tags[CENSORLY_TAGS_KEY] = payload
        self.task.tags = tags
        self.task.save(update_fields=['tags'])
        play = self.client.get(f'/censorly/r/{self.share_hash}/')
        self.assertEqual(play.status_code, 200)
        self.assertContains(play, 'censorly-root')
        self.assertContains(play, 'id="censorly-fetched"')
        match = re.search(
            r'<script id="censorly-bootstrap" type="application/json">(.*?)</script>',
            play.content.decode(),
        )
        self.assertIsNotNone(match)
        bootstrap = json.loads(match.group(1))
        self.assertEqual(
            bootstrap.get('wiki_fetched_label'),
            'Версия статьи в Википедии на момент 5 октября 2026 года',
        )
        self.assertContains(play, 'https://redactle.net')
        self.assertContains(play, 'мы благодарны им за идею цензурок')
        self.assertContains(play, 'aria-pressed="true"')
        self.assertContains(play, 'placeholder="Слово"')
        self.assertNotContains(play, 'Полная статья на Википедии')
        self.assertNotContains(play, 'id="censorly-attempts"')

        context_match = re.search(
            r'id="censorly-root"[^>]*data-context-token="([^"]+)"',
            play.content.decode(),
        )
        self.assertIsNotNone(context_match)
        context_token = unescape(context_match.group(1))
        timing_context_match = re.search(
            r'data-gameplay-context="([^"]+)"', play.content.decode(),
        )
        self.assertIsNotNone(timing_context_match)
        timing_context_token = unescape(timing_context_match.group(1))
        session_id = str(uuid4())
        timing = self.client.post(
            f'/censorly/r/{self.share_hash}/timing/',
            data=json.dumps({
                'action': 'start',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 1,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=timing_context_token,
        )
        self.assertEqual(timing.status_code, 200)

        guess = self.client.post(
            f'/censorly/r/{self.share_hash}/guess/',
            data=json.dumps({'word': 'столица', 'timing_session_id': session_id}),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=context_token,
        )
        self.assertEqual(guess.status_code, 200)
        data = guess.json()
        self.assertIn(data['status'], ('hit', 'miss', 'won'))
        solved_data = data
        if data['status'] != 'won':
            self.assertNotIn('title_tokens', data)
            self.assertNotIn('body_tokens', data)
            self.assertIn('state_delta', data)
            solved = self.client.post(
                f'/censorly/r/{self.share_hash}/guess/',
                data=json.dumps({
                    'word': self.puzzle['wiki_title'],
                    'timing_session_id': session_id,
                }),
                content_type='application/json',
                HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=context_token,
            )
            self.assertEqual(solved.status_code, 200)
            solved_data = solved.json()
        self.assertEqual(solved_data['status'], 'won')
        self.assertTrue(solved_data['daily_timing']['completed'])
        self.assertIsNotNone(solved_data['daily_timing']['frozen_ms'])

    def test_hint_response_carries_only_changed_tokens(self):
        from games.puzzles.censorly.article.redact import title_opening_lemmas

        self.client.force_login(self.staff)
        title_lemmas = title_opening_lemmas(self.puzzle)
        target = next(
            token for token in self.puzzle['body_tokens']
            if token.get('kind') == 'content'
            and token.get('lemma') not in title_lemmas
            and token.get('initially_open') is not True
        )

        response = self.client.post(
            f'/censorly/r/{self.share_hash}/hint/',
            data=json.dumps({'token_id': target['id']}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200, response.json())
        data = response.json()
        self.assertEqual(data['status'], 'hint')
        self.assertNotIn('подсказк', data['meta_bar_html'])
        self.assertNotIn('title_tokens', data)
        self.assertNotIn('body_tokens', data)
        updated = {token['id'] for token in data['state_delta']['token_updates']}
        self.assertIn(target['id'], updated)
        self.assertEqual(updated, set(data['newly_revealed']))
        page = self.client.get(f'/censorly/r/{self.share_hash}/')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['task_ui']['hints_label'], '1 подсказка')
        self.assertNotIn('alphabetty_hints_label', page.context['task_ui'])
        self.assertEqual(page.context['hints_taken'], 1)
        self.assertNotContains(page, '1 подсказка')

    def test_initially_open_word_api_does_not_record_attempt(self):
        self.client.force_login(self.staff)

        response = self.client.post(
            f'/censorly/r/{self.share_hash}/guess/',
            data=json.dumps({'word': 'и'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'initially_open')
        self.assertEqual(data['error'], 'Это слово уже открыто изначально')
        self.assertEqual(data['state_delta']['attempts'], 0)
        self.assertFalse(Attempt.manager.filter(task=self.task, user=self.staff).exists())
        self.assertFalse(
            ChainTaskState.objects.filter(task=self.task, user=self.staff).exists()
        )

    def test_hub_is_public_when_ready(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get('/censorly/').status_code, 200)
        self.client.force_login(self.staff)
        response = self.client.get('/censorly/')
        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.content.decode(),
            r'new-heading--page">\s*Цензурка\s*</h1>',
        )

    def test_hub_renders_calendar_and_actor_progress(self):
        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        self.game.tags = {'censorly_publish_start': '2026-10-01T00:00:00+03:00'}
        self.game.save(update_fields=['tags'])
        ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.staff,
            game_mode='general',
            state=json.dumps({'guesses': [{'word': 'кот', 'hits': 1}], 'won': True}),
        )

        self.client.force_login(self.staff)
        response = self.client.get('/censorly/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'daily-archive-censorly')
        self.assertContains(response, '🔄 1 попытка')
        self.assertContains(response, 'data-fully-solved="1"')

    def test_numbered_slot_of_a_former_random_game_stays_in_the_schedule(self):
        # Early accepted offers renumbered the random game's own link into
        # the schedule and kept its RandomCensorlyGame row (prod №37, №51–53).
        from datetime import datetime, timezone as dt_timezone

        from games.sections.hub import get_scheduled_section_hub_card
        from games.site.pages.hub.cards import _published_numbers

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        link.number = '1'
        link.name = 'Цензурка #1'
        link.share_hash = None
        link.save(update_fields=['number', 'name', 'share_hash'])
        self.assertTrue(
            RandomCensorlyGame.objects.filter(task_group=self.task.task_group).exists()
        )
        self.game.tags = {'censorly_publish_start': '2026-10-01T00:00:00+03:00'}
        self.game.save(update_fields=['tags'])
        now = datetime(2026, 10, 1, 9, 0, tzinfo=dt_timezone.utc)

        self.assertEqual(
            [link.number for link in GameTaskGroup.sorted_links(game=self.game)], ['1'],
        )
        self.assertEqual(
            [link.number for link in GameTaskGroup.sorted_links(list(GameTaskGroup.objects.filter(game=self.game)))],
            ['1'],
        )
        card = get_scheduled_section_hub_card(
            self.game, published_numbers=_published_numbers(self.game), now=now,
        )
        self.assertEqual(card['cta_number'], '1')
        self.assertTrue(card['is_today'])

    def test_share_hash_of_a_former_random_game_opens_its_schedule_slot(self):
        from django.test import RequestFactory

        from games.site.views.daily import censorly as censorly_views

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        link.number = '1'
        link.save(update_fields=['number'])
        self.assertEqual(link.share_hash, self.share_hash)
        self.game.tags = {'censorly_publish_start': '2026-10-01T00:00:00+03:00'}
        self.game.save(update_fields=['tags'])

        request = RequestFactory().get(f'/censorly/{self.share_hash}/')
        request.user = self.plain
        _game, task, meta, error = censorly_views._load_visible_task(request, self.share_hash)

        self.assertIsNone(error)
        self.assertEqual(task, self.task)
        self.assertFalse(meta['is_random'])
        self.assertEqual(meta['schedule_number'], 1)

    def test_random_hash_link_stays_out_of_the_schedule(self):
        self.assertEqual(list(GameTaskGroup.sorted_links(game=self.game)), [])
        self.assertEqual(
            GameTaskGroup.sorted_links(list(GameTaskGroup.objects.filter(game=self.game))), [],
        )

    def test_hub_shows_like_totals_and_next_transition(self):
        from datetime import timedelta

        from django.utils import timezone

        from games.models import Like

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()
        link.number = '1'
        link.save(update_fields=['number'])
        today = timezone.localdate()
        self.game.tags = {
            'censorly_publish_start': f'{(today - timedelta(days=1)).isoformat()}T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        future_group = TaskGroup.objects.create(label='censorly_future_slot')
        GameTaskGroup.objects.create(
            game=self.game,
            task_group=future_group,
            number='3',
            name='Цензурка #3',
        )
        Like.manager.create(task=self.task, user=self.plain, value=1)

        self.client.force_login(self.plain)
        response = self.client.get('/censorly/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Лайков: 1, дизлайков: 0"')
        self.assertContains(response, 'data-live-next-transition-at=')
        # Карточка названа закрытой статьёй, номер — рядом с датой.
        self.assertContains(response, '<span>№1</span>')
        self.assertNotContains(response, 'Цензурка №1</strong>')

    def test_solved_archive_row_stays_open_when_club_archive_is_enabled(self):
        from datetime import timedelta

        from django.utils import timezone

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        tags = dict(self.game.tags or {})
        tags['censorly_public'] = True
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.plain,
            game_mode='general',
            state=json.dumps({'guesses': [{'word': 'кот', 'hits': 1}], 'won': True}),
        )
        self.client.force_login(self.plain)

        with patch('games.club.access.archive.scheduled_number_requires_club', return_value=True), \
             patch('games.club.access.archive.user_can_access_scheduled_number', return_value=False):
            response = self.client.get('/censorly/')

        self.assertEqual(response.status_code, 200)
        row = next(row for row in response.context['rows'] if row['number'] == 1)
        self.assertTrue(row['is_fully_solved'])
        self.assertFalse(row['is_archive_locked'])

    def test_hub_hides_unpublished_slots_during_soft_launch(self):
        from datetime import timedelta

        from django.utils import timezone

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        start = (timezone.localdate() + timedelta(days=3)).isoformat()
        self.game.tags = {'censorly_publish_start': f'{start}T00:00:00+03:00'}
        self.game.save(update_fields=['tags'])

        self.client.force_login(self.staff)
        with patch('games.daily.activity.active_days', return_value=1):
            response = self.client.get('/censorly/')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'censorly-1')
        self.assertContains(response, 'Случайная игра')

    def test_today_follows_calendar_number_and_last_skips_share_hash(self):
        from datetime import timedelta

        from django.utils import timezone

        from games.daily.catalog.censorly import CENSORLY_PUBLISH_START_TAG
        from games.daily.page.section import MOSCOW

        today = timezone.now().astimezone(MOSCOW).date()
        # Current calendar number is 3. Editions 1 and 2 are already out; 3 is not created.
        start = today - timedelta(days=2)
        self.game.tags = {
            CENSORLY_PUBLISH_START_TAG: f'{start.isoformat()}T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        checker = CheckerType.objects.get(id='censorly')
        for number in ('1', '2'):
            task_group = TaskGroup.objects.create(
                label=f'censorly:sched-{number}', checker=checker, points=1,
            )
            GameTaskGroup.objects.create(
                game=self.game, task_group=task_group, number=number, name=f'Цензурка #{number}',
            )
        self.client.force_login(self.plain)

        today_response = self.client.get('/censorly/today/')
        self.assertEqual(today_response.status_code, 302)
        self.assertEqual(today_response['Location'], '/censorly/3/')

        last_response = self.client.get('/censorly/last/')
        self.assertEqual(last_response.status_code, 302)
        self.assertEqual(last_response['Location'], '/censorly/2/')

    def test_today_and_last_without_numbered_editions_go_to_hub(self):
        self.client.force_login(self.plain)

        today_response = self.client.get('/censorly/today/')
        self.assertEqual(today_response.status_code, 302)
        self.assertEqual(today_response['Location'], '/censorly/')

        last_response = self.client.get('/censorly/last/')
        self.assertEqual(last_response.status_code, 302)
        self.assertEqual(last_response['Location'], '/censorly/')


class CensorlyPuzzleStorageTests(TestCase):
    def test_puzzle_roundtrip_in_tags(self):
        _game, task, _h, puzzle = _make_puzzle_task()
        loaded = puzzle_from_task(task)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded['wiki_title'], puzzle['wiki_title'])
        self.assertEqual(len(loaded['title_tokens']), len(puzzle['title_tokens']))
        self.assertEqual(loaded['body_text'], puzzle['body_text'])
        self.assertEqual(loaded['splitter_version'], puzzle['splitter_version'])

    def test_saved_puzzle_without_text_resplits_endings(self):
        from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION
        from games.puzzles.censorly.text.tokenize import HEADING_END, HEADING_LEVEL_SEP, HEADING_START

        title = 'Тактика (военное дело)'
        body = (
            f'Тактика изучает дело армии.\n'
            f'{HEADING_START}2{HEADING_LEVEL_SEP}История города{HEADING_END}\n'
            'Дальше одно сражение.'
        )
        _game, task, _h, puzzle = _make_puzzle_task(title=title, body=body)
        stale_tokens = []
        for key in ('title_tokens', 'body_tokens'):
            bare = []
            for tok in puzzle[key]:
                item = {k: v for k, v in tok.items() if k not in ('ending', 'stem_length')}
                bare.append(item)
            stale_tokens.append(bare)
        task.tags = {
            CENSORLY_TAGS_KEY: {
                'wiki_title': title,
                'wiki_pageid': 70183,
                'truncated': False,
                'title_tokens': stale_tokens[0],
                'body_tokens': stale_tokens[1],
            },
        }
        task.save(update_fields=['tags'])

        loaded = puzzle_from_task(task)
        title_endings = {
            tok['surface']: tok.get('ending') or ''
            for tok in loaded['title_tokens']
            if tok.get('kind') == 'content'
        }
        self.assertEqual(title_endings['Тактика'], 'а')
        self.assertEqual(title_endings['дело'], 'о')
        self.assertEqual(title_endings['военное'], 'ое')
        heading = [
            tok['surface']
            for tok in loaded['body_tokens']
            if tok.get('in_heading') and tok.get('kind') == 'content'
        ]
        self.assertEqual(heading, ['История', 'города'])
        self.assertEqual(loaded['splitter_version'], CENSORLY_SPLITTER_VERSION)
        self.assertIn('Тактика изучает дело', loaded['body_text'])
        task.refresh_from_db()
        stored = task.tags[CENSORLY_TAGS_KEY]
        self.assertEqual(stored['splitter_version'], CENSORLY_SPLITTER_VERSION)
        self.assertEqual(stored['wiki_pageid'], 70183)
        self.assertIsNone(stored.get('wiki_revid'))

    def test_stale_version_resplits_stored_text(self):
        _game, task, _h, puzzle = _make_puzzle_task(
            title='Тактика',
            body='Тактика ведёт дело.',
        )
        payload = dict(task.tags[CENSORLY_TAGS_KEY])
        payload['splitter_version'] = 0
        payload['body_text'] = 'Тактика ведёт дело.'
        for tok in payload['title_tokens']:
            tok.pop('ending', None)
            tok.pop('stem_length', None)
        task.tags = {CENSORLY_TAGS_KEY: payload}
        task.save(update_fields=['tags'])

        loaded = puzzle_from_task(task)
        title = next(tok for tok in loaded['title_tokens'] if tok['surface'] == 'Тактика')
        self.assertEqual(title.get('ending'), 'а')
        self.assertEqual(loaded['body_text'], 'Тактика ведёт дело.')

    def test_current_split_cache_is_not_rebuilt(self):
        _game, task, _h, _puzzle = _make_puzzle_task(
            title='Тактика',
            body='Тактика ведёт дело.',
        )
        payload = dict(task.tags[CENSORLY_TAGS_KEY])
        for tok in payload['title_tokens']:
            if tok.get('surface') == 'Тактика':
                tok.pop('ending', None)
                tok.pop('stem_length', None)
        task.tags = {CENSORLY_TAGS_KEY: payload}
        task.save(update_fields=['tags'])

        loaded = puzzle_from_task(task)
        title = next(tok for tok in loaded['title_tokens'] if tok['surface'] == 'Тактика')
        self.assertNotIn('ending', title)

    def test_current_puzzle_payload_is_cached_until_task_revision_changes(self):
        from games.puzzles.censorly.play import _cached_current_puzzle_payload

        _game, task, _h, _puzzle = _make_puzzle_task(
            title='Тактика', body='Тактика ведёт дело.',
        )
        _cached_current_puzzle_payload.cache_clear()
        # The stored sense choices (two queries) are read on every load; the
        # article itself only when the task changed.
        with self.assertNumQueries(3):
            first = puzzle_from_task(task)
        with self.assertNumQueries(2):
            second = puzzle_from_task(task)
        self.assertEqual(first, second)

        payload = dict(task.tags[CENSORLY_TAGS_KEY])
        payload['body_text'] = 'Тактика ведёт новое дело.'
        task.tags = {CENSORLY_TAGS_KEY: payload}
        task.save(update_fields=['tags'])
        with self.assertNumQueries(3):
            refreshed = puzzle_from_task(task)
        self.assertEqual(refreshed['body_text'], 'Тактика ведёт новое дело.')


class CensorlyWikiHelperTests(TestCase):
    def test_fetch_article_requests_parsed_html_and_converts_its_lists(self):
        from games.puzzles.censorly.article.wiki import fetch_article

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    'parse': {
                        'pageid': 42,
                        'revid': 123,
                        'title': 'Пример',
                        'properties': {},
                        'text': (
                            '<div class="mw-content-ltr mw-parser-output" lang="ru">'
                            '<p>' + ('Достаточно длинный вводный абзац. ' * 20)
                            + '</p><ul><li>Первый пункт.</li>'
                            '<li>Второй пункт.</li></ul></div>'
                        ),
                    },
                }

        class Session:
            params = None

            def get(self, _url, *, params, headers, timeout):
                self.params = params
                return Response()

        session = Session()
        article = fetch_article('Пример', session=session)

        self.assertEqual(session.params['action'], 'parse')
        self.assertEqual(session.params['page'], 'Пример')
        self.assertIn('• Первый пункт.\u2028• Второй пункт.', article.extract)
        self.assertEqual(article.pageid, 42)
        self.assertEqual(article.revid, 123)

    def test_fetch_article_rejects_missing_and_disambiguation_pages(self):
        from games.puzzles.censorly.article.wiki import CensorlyArticleRejected, fetch_article

        class Session:
            def __init__(self, data):
                self.data = data

            def get(self, _url, *, params, headers, timeout):
                data = self.data

                class Response:
                    def raise_for_status(self):
                        return None

                    def json(self):
                        return data

                return Response()

        missing = {'error': {'code': 'missingtitle', 'info': "The page you specified doesn't exist."}}
        with self.assertRaisesMessage(CensorlyArticleRejected, 'Статья не найдена'):
            fetch_article('Нет такой', session=Session(missing))
        disambiguation = {'parse': {
            'pageid': 7, 'revid': 1, 'title': 'Мир', 'properties': {'disambiguation': ''},
            'text': '<p>' + 'Слово. ' * 100 + '</p>',
        }}
        with self.assertRaisesMessage(CensorlyArticleRejected, 'неоднозначности'):
            fetch_article('Мир', session=Session(disambiguation))

    def test_parsed_html_keeps_quotations_and_drops_what_extracts_dropped(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import QUOTE_END, QUOTE_START

        raw = (
            '<div class="mw-content-ltr mw-parser-output" lang="ru">'
            '<table class="infobox"><tr><td>Страна<br />Италия</td></tr></table>'
            '<div class="hatnote">Не путать с чем-то.</div>'
            '<p>Вот что написал поэт Марциал об этом сражении:\n</p>\n'
            '<link rel="mw-deduplicated-inline-style" href="mw-data:TemplateStyles:r1" />'
            '<div class="ts-Цитата"><blockquote><div class="poem">\n'
            '<p>«Прискус и Верус продолжали бой,<br />\n'
            'Но долгое время силы были равны.<sup class="reference"><a>[3]</a></sup>»\n</p>\n'
            '</div></blockquote></div>\n'
            '<figure><img alt="Колизей" /><figcaption>Модель Рима</figcaption></figure>'
            '<p>Долгое время Колизей был местом зрелищ.</p>'
            '<blockquote><p>Первый абзац цитаты.</p><p>Второй абзац цитаты.</p>'
            '<div class="ts-Конец_цитаты-source">— <cite>Светоний</cite></div></blockquote>'
            '<div class="mw-heading mw-heading2"><h2 id="x">История</h2></div>'
            '<p>Текст раздела.</p></div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertNotIn('Италия', cleaned)
        self.assertNotIn('Не путать', cleaned)
        self.assertNotIn('Модель Рима', cleaned)
        self.assertNotIn('[3]', cleaned)
        self.assertIn(
            'сражении:\n\n' + QUOTE_START
            + '«Прискус и Верус продолжали бой,\u2028Но долгое время силы были равны.»'
            + QUOTE_END + '\n\nДолгое время',
            cleaned,
        )
        self.assertIn(
            QUOTE_START + 'Первый абзац цитаты.\n\nВторой абзац цитаты.\n\n— Светоний'
            + QUOTE_END + '\n\n== История ==',
            cleaned,
        )

    def test_quotation_tokens_carry_in_quote_to_the_client(self):
        from games.puzzles.censorly.text.tokenize import (
            QUOTE_END,
            QUOTE_START,
            reconstruct_body_text,
            tokenize_text,
        )

        text = f'Марциал написал:\n\n{QUOTE_START}Прискус и Верус бились{QUOTE_END}\n\nКонец.'
        tokens = tokenize_text(text)
        quoted = ''.join(tok['surface'] for tok in tokens if tok.get('in_quote'))
        self.assertEqual(quoted, 'Прискус и Верус бились')
        self.assertNotIn('in_quote', next(tok for tok in tokens if tok['surface'] == 'Конец'))
        self.assertEqual(reconstruct_body_text(tokens), text)
        # A quote cut off by trimming runs to the end; a stray end is dropped.
        self.assertTrue(tokenize_text(f'А {QUOTE_START}Б')[-1].get('in_quote'))
        self.assertEqual(
            [tok['surface'] for tok in tokenize_text(f'А{QUOTE_END} Б')], ['А', ' ', 'Б'],
        )

        payload = build_puzzle_payload(wiki_title='Колизей', body_text=text)
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        public_quote = [tok for tok in view['body_tokens'] if tok.get('in_quote')]
        self.assertEqual(len(public_quote), len([tok for tok in tokens if tok.get('in_quote')]))
        self.assertTrue(any(not tok['revealed'] for tok in public_quote))

    def test_html_extract_keeps_math_lists_tables_and_drops_reference_marks(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        raw = (
            '<p>Формула <math alttext="{\\displaystyle x = 1}">'
            '<semantics><annotation encoding="application/x-tex">ignored'
            '</annotation></semantics></math>'
            '<sup class="reference"><a>[7]</a></sup></p>'
            '<ol><li>Первый</li><li>Второй</li></ol>'
            '<table><tr><th>Имя</th><th>Значение</th></tr>'
            '<tr><td>А</td><td>1</td></tr></table>'
        )

        marked = _html_extract_to_text(raw)
        self.assertNotIn('[7]', marked)
        self.assertIn('{\\displaystyle x = 1}', marked)
        self.assertIn('# Первый\n# Второй', marked)
        # TextExtracts never delivered tables; parsed HTML drops them the same way.
        self.assertNotIn('Значение', marked)
        cleaned = clean_wiki_extract(marked, mark_formulas=True)
        self.assertIn('1. Первый\u20282. Второй', cleaned)

    def test_html_extract_rebuilds_native_mathml_without_alttext(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def formula(body: str) -> str:
            return (
                '<math class="mwe-math-element mwe-math-element-inline" '
                'xmlns="http://www.w3.org/1998/Math/MathML"><mrow><mstyle displaystyle="true">'
                f'{body}</mstyle></mrow></math>'
            )

        square = '<msup><mi>{0}</mi><mrow><mn>2</mn></mrow></msup>'
        raw = (
            '<p>Катеты равны ' + formula('<mi>a</mi>') + ' и ' + formula('<mi>b</mi>')
            + ', выполнено соотношение '
            + formula(square.format('a') + '<mo>+</mo>' + square.format('b')
                      + '<mo>=</mo>' + square.format('c'))
            + '. Также ' + formula(
                '<mi>s</mi><mo>=</mo><msqrt><mfrac><mi>x</mi><mn>2</mn></mfrac></msqrt>'
                '<mo>,</mo><mspace width="1em"></mspace>'
                '<mi>cos</mi><mo>&#x2061;</mo><mi>θ</mi><mo>=</mo><mn>0</mn>'
            ) + '.</p>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw), mark_formulas=True)
        self.assertIn('Катеты равны a и b, выполнено соотношение', cleaned)
        self.assertIn('a² + b² = c²', cleaned)
        self.assertIn('√(x/2)', cleaned)
        self.assertIn('cos', cleaned)
        self.assertNotIn('\\', cleaned)

    def test_formula_opening_a_table_cell_keeps_the_space_after_it(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def formula(name: str) -> str:
            return f'<math class="mwe-math-element"><mrow><mi>{name}</mi></mrow></math>'

        raw = (
            '<table class="wikitable"><tr><td>' + formula('a') + ' и ' + formula('b')
            + '&#160;— катеты</td><td><div>' + formula('S') + '</div> (формула Герона)</td>'
            '</tr></table>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw), mark_formulas=True)
        self.assertIn('a и b — катеты', cleaned)
        self.assertIn('S (формула Герона)', cleaned)

    def test_native_mathml_constructs_match_their_tex_rendering(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def render(body: str) -> str:
            raw = f'<p>Ф <math><mrow><mstyle displaystyle="true">{body}</mstyle></mrow></math> к</p>'
            return clean_wiki_extract(_html_extract_to_text(raw), mark_formulas=True)

        binom = (
            '<mrow><mrow><mo>(</mo></mrow><mfrac linethickness="0"><mi>n</mi><mi>k</mi></mfrac>'
            '<mrow><mo>)</mo></mrow></mrow>'
        )
        self.assertIn('C(n, k)', render(binom + '<mo>=</mo><mn>1</mn>'))
        primed = render(
            '<msubsup><mi>E</mi><mi>y</mi><mo>′</mo></msubsup><mo>=</mo>'
            '<msup><mi>f</mi><mo>″</mo></msup>'
        )
        self.assertIn("E'", primed)
        self.assertIn("f''", primed)
        self.assertNotIn('′', primed)
        self.assertIn('ℝ', render('<mi>x</mi><mo>∈</mo><mi mathvariant="double-struck">R</mi>'))
        self.assertIn('det D', render('<mo>det</mo><mi>D</mi><mo>=</mo><mn>0</mn>'))
        summed = render(
            '<munderover><mo>∑</mo><mrow><mi>k</mi><mo>=</mo><mn>0</mn></mrow><mi>n</mi></munderover>'
            '<mfrac><mn>1</mn><mi>k</mi></mfrac><mo>=</mo><mi>S</mi>'
        )
        self.assertIn('ⁿ 1/k', summed)
        self.assertNotIn('·', summed)
        system = render(
            '<mrow><mo>{</mo><mtable><mtr><mtd><mi>x</mi><mo>=</mo><mn>1</mn></mtd></mtr>'
            '<mtr><mtd><mi>y</mi><mo>=</mo><mn>2</mn></mtd></mtr></mtable><mo fence="true"></mo></mrow>'
        )
        self.assertIn('{x = 1; y = 2', system)

    def test_paragraph_with_inline_formula_keeps_its_paragraph_break(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import DISPLAY_END, DISPLAY_START

        def formula(name: str) -> str:
            return f'<math><mrow><mstyle displaystyle="true"><mi>{name}</mi></mstyle></mrow></math>'

        raw = (
            '<div class="mw-heading mw-heading2"><h2>Формулировки</h2></div>\n'
            f'<p>Катеты равны {formula("a")} и {formula("b")}.\n</p>'
            f'<p>Обратная теорема верна для {formula("c")}, так что:\n</p>'
            f'<dl><dd>{formula("d")}.</dd></dl>\n'
            f'<p>Методом разделения переменных выводится {formula("e")}.</p>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw), mark_formulas=True)
        self.assertIn('== Формулировки ==\n\nКатеты равны a и b.', cleaned)
        self.assertIn('b.\n\nОбратная теорема', cleaned)
        # A formula alone on its «:» line is a display formula, its full stop
        # included; the next paragraph starts after it.
        self.assertIn(f'так что:\n{DISPLAY_START}d.{DISPLAY_END}\n\nМетодом', cleaned)
        # TextExtracts padding around a formula inside a sentence still joins.
        joined = clean_wiki_extract(
            'Скорость\n\n{\\displaystyle v} соответствует норме.', mark_formulas=True,
        )
        self.assertEqual(joined, 'Скорость v соответствует норме.')

    def test_formula_alone_on_its_line_is_a_centered_display_block(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import (
            DISPLAY_END,
            DISPLAY_START,
            FORMULA_END,
            FORMULA_START,
            reconstruct_body_text,
            tokenize_text,
        )

        def formula(tex_mathml: str, display: str = '') -> str:
            return f'<math{display}><mrow><mstyle displaystyle="true">{tex_mathml}</mstyle></mrow></math>'

        equation = formula('<mi>a</mi><mo>=</mo><mi>b</mi>')
        raw = (
            # «Арифметическая прогрессия»: <center> between two paragraphs, the
            # sentence going on after it in lowercase.
            '<p>Последовательность вида\n</p>\n'
            f'<center>{equation}<sup class="reference"><a>[1]</a></sup></center>\n'
            '<p>то есть числа.\n</p>'
            # A formula alone in a paragraph, its full stop after it.
            f'<p>Отсюда:\n</p><p>{equation}.\n</p><p>Итак, верно.</p>'
            # display="block" in the middle of a paragraph.
            f'<p>Причём {formula("<mi>c</mi><mo>=</mo><mi>d</mi>", ' display="block"')} всегда.</p>'
            # A formula in a sentence stays inline.
            f'<p>Если {equation}, то верно.</p>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw), mark_formulas=True)
        display = f'{DISPLAY_START}{FORMULA_START}a = b{FORMULA_END}'
        self.assertIn(f'Последовательность вида\n{display}{DISPLAY_END}\n\nто есть числа.', cleaned)
        self.assertIn(f'Отсюда:\n{display}.{DISPLAY_END}\n\nИтак, верно.', cleaned)
        self.assertIn(f'Причём\n{DISPLAY_START}{FORMULA_START}c = d{FORMULA_END}{DISPLAY_END}\n\nвсегда.', cleaned)
        self.assertIn(f'Если {FORMULA_START}a = b{FORMULA_END}, то верно.', cleaned)
        self.assertEqual(cleaned.count(DISPLAY_START), 3)

        tokens = tokenize_text(cleaned)
        blocks = [tok['block'] for tok in tokens if tok['kind'] == 'block']
        self.assertEqual(blocks, ['display_start', 'display_end'] * 3)
        # Formula markers only steer tokenizing; the blocks are kept.
        self.assertEqual(
            reconstruct_body_text(tokens), cleaned.replace(FORMULA_START, '').replace(FORMULA_END, ''),
        )

    def test_formula_in_a_data_table_or_with_prose_is_not_a_display_block(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text
        from games.puzzles.censorly.text.tokenize import DISPLAY_START

        equation = '<math><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow></math>'
        raw = (
            f'<table class="wikitable"><tr><td><center>{equation}</center></td><td>x</td></tr></table>'
            f'<dl><dd>{equation}, где a — сторона.</dd></dl>'
            f'<dl><dt>Термин</dt><dd>{equation}</dd></dl>'
        )

        self.assertNotIn(DISPLAY_START, _html_extract_to_text(raw))

    def test_collapsible_table_with_one_cell_is_a_collapsed_block(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import (
            DETAILS_END,
            DETAILS_START,
            DETAILS_SUMMARY_END,
            DISPLAY_END,
            DISPLAY_START,
            TABLE_START,
        )

        equation = '<math><mrow><mi>a</mi><mo>=</mo><mi>b</mi></mrow></math>'
        proof = (
            '<table class="wikitable collapsible collapsed" width="100%">\n'
            '<tbody><tr>\n<th>Доказательство\n</th></tr>\n<tr>\n'
            f'<td>Запишем сумму:\n<p>{equation}\n</p><p>Что и требовалось.\n</p></td></tr></tbody></table>'
        )
        data = (
            '<table class="wikitable mw-collapsible"><tr><th>Год</th><th>Число</th></tr>'
            '<tr><td>1990</td><td>12</td></tr></table>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(proof + data))
        self.assertTrue(cleaned.startswith(f'{DETAILS_START}Доказательство{DETAILS_SUMMARY_END}'), cleaned)
        self.assertIn(f'Запишем сумму:\n{DISPLAY_START}a = b{DISPLAY_END}\n\nЧто и требовалось.{DETAILS_END}', cleaned)
        # More cells than a title and a body: a data table that folds.
        self.assertIn(TABLE_START, cleaned)
        open_proof = _html_extract_to_text(proof.replace(' collapsed', ''))
        self.assertTrue(open_proof.startswith(f'{DETAILS_START}open'), open_proof)
        # A collapsible frame that is not a wikitable stays out of the text.
        self.assertEqual(_html_extract_to_text(proof.replace('wikitable ', 'navbox ')), '')

    def test_formula_text_spacing_and_fractions(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def render(mathml: str) -> str:
            text = clean_wiki_extract(_html_extract_to_text(f'<p>Ф <math>{mathml}</math> к</p>'))
            return text.removeprefix('Ф ').removesuffix(' к')

        def tex(source: str) -> str:
            return clean_wiki_extract('{\\displaystyle ' + source + '}')

        # A list comma is spaced as MathJax draws it; not inside an index.
        self.assertEqual(
            render('<msub><mi>a</mi><mn>1</mn></msub><mo>,</mo><msub><mi>a</mi><mn>2</mn></msub>'
                   '<mo>,</mo><msub><mi>S</mi><mrow><mi>m</mi><mo>,</mo><mi>n</mi></mrow></msub>'),
            'a₁, a₂, S₍m,n₎',
        )
        self.assertEqual(tex(r'a\iff b \Longleftrightarrow c'), 'a ⟺ b ⟺ c')
        self.assertEqual(tex('1,-1,-3, (-x), a-b'), '1, −1, −3, (−x), a − b')
        self.assertEqual(tex(r'\sum_{i=1}^{n}a_{i} + \prod_{i=1}^{n}(a_i)'), '∑ᵢ₌₁ⁿ aᵢ + ∏ᵢ₌₁ⁿ (aᵢ)')
        self.assertEqual(tex(r'\lim_{n\to\infty}a_{n}'), 'lim₍n → ∞₎ aₙ')
        # A number or a letter with its indices needs no parentheses.
        self.assertEqual(
            tex(r'\frac{1}{3}S_{3n} + \frac{a_1+a_n}{2} + \frac{S_{2n}}{2n} + a_{\frac{n+1}{2}}'),
            '1/3 · S₃ₙ + (a₁ + aₙ)/2 + S₂ₙ/(2n) + a₍(n + 1)/2₎',
        )
        # A bare denominator does not take what follows it.
        self.assertEqual(tex(r'10^{\frac{1}{5}(m-M)} + \frac{1}{2}\int r\,dr'), '10^(1/5 · (m − M)) + 1/2 ∫ r dr')
        self.assertEqual(tex(r'E=-L\frac{dI}{dt}'), 'E = −L · (dI)/(dt)')
        # An unbraced decimal comma between two numbers stays a decimal.
        self.assertEqual(
            render('<mn>0</mn><mo>,</mo><mn>81</mn><mo>+</mo><mn>1</mn><mo>,</mo><mn>2</mn><mo>,</mo><mn>3</mn>'),
            '0,81 + 1, 2, 3',
        )

    def test_fetch_article_parses_a_saved_revision(self):
        from games.puzzles.censorly.article import wiki

        body = '<p>' + 'Кот живёт в доме и ловит мышей. ' * 20 + '</p>'
        response = Mock()
        response.json.return_value = {
            'parse': {'title': 'Кот', 'pageid': 7, 'revid': 555, 'text': body},
        }
        session = Mock()
        session.get.return_value = response

        article = wiki.fetch_article('Кот', revid=555, session=session)

        params = session.get.call_args.kwargs['params']
        self.assertEqual(params['oldid'], 555)
        self.assertNotIn('page', params)
        self.assertEqual(article.revid, 555)

    def test_deeply_nested_native_mathml_converts_in_linear_time(self):
        import time

        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        depth = 60
        body = '<mrow>' * depth + '<mi>x</mi><mo>+</mo><mn>1</mn>' + '</mrow>' * depth
        started = time.monotonic()
        text = _html_extract_to_text(f'<p>Ф <math>{body}</math> к</p>')
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIn('x+1', text)

    def test_html_extract_keeps_large_lists_and_mathml_alttext(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        rows = ''.join(
            f'<li><b>{index}</b> Элемент {index} '
            f'<span class="mwe-math-element"><span style="display: none;">'
            f'<math alttext="{{\\displaystyle x_{index} = {index}}}">'
            '<semantics><mi>x</mi><annotation>ignored</annotation></semantics>'
            '</math></span><img class="mwe-math-fallback-image-inline" alt="fallback" /></span></li>'
            for index in range(1, 121)
        )
        raw = '<ul>' + rows + '</ul>'

        marked = _html_extract_to_text(raw)
        self.assertEqual(sum(line.startswith('* ') for line in marked.splitlines()), 120)
        self.assertIn('* 120 Элемент 120 {\\displaystyle x_120 = 120}', marked)
        self.assertNotIn('ignored', marked)
        self.assertNotIn('fallback', marked)

        cleaned = clean_wiki_extract(marked, mark_formulas=True)
        # Short formula items are list structure, not a MathML glyph dump.
        self.assertEqual(cleaned.count('• '), 120)
        self.assertIn('• 1 Элемент 1 ', cleaned)
        short_items = clean_wiki_extract(
            'Пример:\n* a = 1\n* b = 2\n* c = 3\n* d {\\displaystyle d = 4}', mark_formulas=True,
        )
        self.assertIn('• a = 1 • b = 2 • c = 3 • d ', short_items)
        # TeX subscripts consume one unbraced atom: x_120 means x₁ followed by 20.
        self.assertIn('x₁20 = 120', cleaned)

    def test_html_extract_keeps_poems_quote_boxes_columns_and_indented_text(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import QUOTE_END, QUOTE_START

        raw = (
            '<div class="mw-parser-output">'
            '<p>Сонет Шлегеля:\n</p>\n<div class="poem">\n'
            '<p>Вяжу одною цепью два катрена:<br />\nДве пары строк.<br />\n'
            '<i>Шлегель</i>\n</p>\n</div>\n'
            '<div role="complementary" class="ts-Врезка floatright">'
            '<div class="ts-Врезка-содержание"><p>Кошка принесла канарейку.\n</p>'
            '<div class="ts-Врезка-подпись">Альфред Брем</div></div></div>\n'
            '<p>Простые числа начинаются так:\n</p>\n'
            '<div style="margin-left:1.6em">2, 3, 5, 7, 11,…</div>\n'
            '<div class="columns" style="column-width: 30em;">'
            '<ul><li>Apium crispum</li>\n<li>Apium petroselinum</li></ul></div>\n'
            '<div class="columns reflist"><ol class="references"><li>Сноска</li></ol></div>\n'
            '<p>Дзен:</p><blockquote><ul><li>Красивое лучше.</li>\n<li>Явное лучше.</li></ul>'
            '<div class="ts-oq"><div class="ts-oq-header">Оригинальный текст (англ.)</div>'
            '<div class="ts-oq-content">Beautiful is better.</div></div></blockquote>'
            '</div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertIn(
            QUOTE_START + 'Вяжу одною цепью два катрена: Две пары строк. Шлегель'
            + QUOTE_END,
            cleaned,
        )
        self.assertIn(
            QUOTE_START + 'Кошка принесла канарейку.\n\nАльфред Брем' + QUOTE_END, cleaned,
        )
        self.assertIn('начинаются так:\n\n2, 3, 5, 7, 11,…\n\n', cleaned)
        self.assertIn('• Apium crispum • Apium petroselinum', cleaned)
        self.assertNotIn('Сноска', cleaned)
        self.assertIn(QUOTE_START + '• Красивое лучше. • Явное лучше.' + QUOTE_END, cleaned)
        self.assertNotIn('Beautiful', cleaned)
        self.assertNotIn('Оригинальный', cleaned)

    def test_html_extract_keeps_definition_terms_on_their_own_line(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        raw = (
            '<div class="mw-parser-output">'
            '<div class="mw-heading mw-heading2"><h2 id="x">Получение</h2></div>\n'
            '<dl><dt>Биосинтез</dt></dl>\n<p>Идёт в три стадии.</p>\n'
            '<p>Вкус продуктов.</p>\n<dl><dt>Суши</dt>\n<dd>Готовятся из риса.</dd>\n'
            '<dt>Сашими</dt>\n<dd>Ломтики рыбы.</dd></dl>\n'
            '<dl><dt>По изотопам:</dt></dl>\n<ul><li>лёгкая вода;</li>\n<li>тяжёлая вода.</li></ul>'
            '<ul><li>Калифорния: BAL Investment, Inc.; Banc of America, Inc.; другие</li></ul>'
            '</div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertIn('== Получение ==\n\nБиосинтез\n\nИдёт в три стадии.', cleaned)
        self.assertIn(
            'Вкус продуктов.\n\nСуши — Готовятся из риса.\n\nСашими — Ломтики рыбы.', cleaned,
        )
        self.assertIn('По изотопам: • лёгкая вода; • тяжёлая вода.', cleaned)
        # A semicolon after an abbreviation is prose, not a formula leftover.
        self.assertIn('Inc.; Banc of America, Inc.; другие', cleaned)

    def test_html_extract_keeps_paragraphs_and_joins_sentence_halves(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        raw = (
            '<p>Первый абзац.</p>\n<p>Второй абзац.</p>\n<p>Цитата: «так».</p>\n'
            '<p>Реакция идёт так:</p>\n<p>Калий горит.</p>\n'
            '<p>Произведение плотности на скорость</p>\n<p>соответствует плотности тока.</p>'
        )

        self.assertEqual(
            clean_wiki_extract(_html_extract_to_text(raw)),
            'Первый абзац.\n\nВторой абзац.\n\nЦитата: «так».\n\nРеакция идёт так:\n\n'
            'Калий горит.\n\nПроизведение плотности на скорость соответствует плотности тока.',
        )

    def test_clean_extract_tidies_dots_detached_commas_and_rare_tex(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        self.assertEqual(
            clean_wiki_extract(
                'В 1924 г.. Во, года.. Да!.. Нет... До −25..−30 °C. '
                r'{\displaystyle {\ce {H2O\ +\ C\ \rightleftarrows \ CO}}}, '
                r'{\displaystyle R\leqslant 4S}, {\displaystyle \prod _{k=1 \atop p_{k}}}, '
                r'{\displaystyle c({\hat {p_{x}}}-i{\hat {p_{y}}})}'
            ),
            'В 1924 г. Во, года. Да!.. Нет... До −25..−30 °C. H₂O + C ⇌ CO, R ≤ 4S, '
            '∏ ₍k = 1, pₖ₎, c(p̂ₓ − ip̂₍y₎)',
        )
        # A footnote on its own source line leaves the comma detached.
        self.assertEqual(
            clean_wiki_extract(_html_extract_to_text(
                '<p>«синдром кошек»\n<sup class="reference">[86]</sup>, согласно которому.</p>'
            )),
            '«синдром кошек», согласно которому.',
        )

    def test_html_extract_keeps_bare_tables_around_text_and_drops_drawn_trees(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import QUOTE_END, QUOTE_START

        tree_row = '<tr>' + '<td>&#160;</td>' * 6 + '<td>род Петрушка</td></tr>'
        raw = (
            '<div class="mw-parser-output"><p>Лист писал:</p>\n'
            '<table><tbody><tr><td><div class="ts-Цитата"><blockquote><p>Какой позор!</p>'
            '</blockquote></div></td></tr></tbody></table>\n'
            f'<table cellspacing="0">{tree_row}</table>\n'
            '<table role="presentation"><tr><td>8 Кислород O</td></tr></table>\n'
            '<div class="plainlist"><ul><li>Ряд один.</li><li>Ряд два.</li></ul></div>'
            '</div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertIn('Лист писал:\n\n' + QUOTE_START + 'Какой позор!' + QUOTE_END, cleaned)
        self.assertNotIn('Петрушка', cleaned)
        self.assertNotIn('Кислород', cleaned)
        self.assertIn('• Ряд один. • Ряд два.', cleaned)

    def test_html_extract_drops_side_boxes_that_are_not_quotations(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import QUOTE_END, QUOTE_START

        def box(content):
            return (
                '<div role="complementary" class="ts-Врезка floatright">'
                f'<div class="ts-Врезка-содержание">{content}</div></div>'
            )

        raw = (
            '<div class="mw-parser-output">'
            + box('<p>Вещественные константы</p><ul><li>ln 2</li><li>ζ(3)</li><li>√2</li>'
                  '<li>ψ</li><li>φ</li><li>√3</li><li>τ</li><li>α</li><li>eπ</li></ul>')
            + box('<div>3,1415926535 8979323846 2643383279 5028841971</div>'
                  '<div class="ts-Врезка-подпись">Первые знаки</div>')
            + '<p>Пи — константа.</p>'
            + box('<p>Кошка принесла канарейку.</p><div class="ts-Врезка-подпись">Брем</div>')
            + r'<p><math alttext="{\displaystyle {\boldsymbol {\pi }}}"></math> — буква.</p>'
            + '</div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertTrue(cleaned.startswith('Пи — константа.'), cleaned)
        self.assertIn(QUOTE_START + 'Кошка принесла канарейку.\n\nБрем' + QUOTE_END, cleaned)
        self.assertIn('π — буква.', cleaned)
        self.assertNotIn('boldsymbol', cleaned)

    def test_display_formula_words_and_numbers_are_hidden_like_text(self):
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START

        text = f'Тождество:\n{FORMULA_START}sin²(x) + cos²(x) = 1, π ≈ 3,14{FORMULA_END}\n\nДалее.'
        payload = build_puzzle_payload(wiki_title='Тест', body_text=text)
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        hidden = {
            source['surface'] for source, public in zip(payload['body_tokens'], view['body_tokens'])
            if not public.get('revealed')
        }
        self.assertTrue({'sin', 'cos', 'x', 'π', '14'} <= hidden, hidden)
        self.assertFalse({'+', '=', '≈'} & hidden)

    def test_index_and_letterlike_letters_are_hidden_and_open_by_their_letter(self):
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        text = f'Формула:\n{FORMULA_START}iℏ · (∂ L)/(∂ xₖ) − ∑ ₖ ₌ ₀³ = aₘₐₓ, ℙ{FORMULA_END}\n\nКонец.'
        payload = build_puzzle_payload(wiki_title='Тест', body_text=text)
        letters = {
            tok['display']: (tok['surface'], tok.get('script'))
            for tok in payload['body_tokens'] if tok.get('display')
        }
        self.assertEqual(letters, {
            'ℏ': ('h', None), 'ₖ': ('k', 'sub'), 'ₘₐₓ': ('max', 'sub'), 'ℙ': ('P', None),
        })

        def shown(view):
            return ''.join(
                tok['text'] if tok.get('revealed') else '█' * tok['length']
                for tok in view['body_tokens']
            )

        hidden = shown(build_public_view(payload, revealed_lemmas=set(), won=False))
        self.assertIn('(∂ █)/(∂ ██) − ∑ █ ₌ ₀³ = ████, █', hidden)
        opened = build_public_view(payload, revealed_lemmas={'k', 'p'}, won=False)
        self.assertIn('(∂ █)/(∂ █ₖ) − ∑ ₖ ₌ ₀³ = ████, ℙ', shown(opened))
        self.assertEqual(
            {tok.get('script') for tok in opened['body_tokens'] if tok.get('script')}, {'sub'},
        )
        weierstrass, info = (
            next(tok for tok in tokenize_text(char) if not tok['surface'].isspace())
            for char in ('℘', 'ℹ')
        )
        self.assertEqual((weierstrass['surface'], weierstrass['display']), ('p', '℘'))
        self.assertNotEqual(info['kind'], 'content')

    def test_html_extract_keeps_data_tables_as_grids(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import (
            BLOCK_ATTR_SEP,
            TABLE_CAPTION,
            TABLE_CELL,
            TABLE_END,
            TABLE_HEADER_CELL,
            TABLE_ROW,
            TABLE_START,
        )

        rows = ''.join(f'<tr><td>Строка {index}</td><td>{"x" * 100}</td></tr>' for index in range(60))
        raw = (
            '<div class="mw-parser-output"><p>Рекордсмены:</p>\n'
            '<table class="wikitable"><caption>Игры\n</caption><tbody><tr>\n<th>#\n</th>\n'
            '<th colspan="2">Футболист\n</th></tr>\n'
            '<tr><td>1</td><td>Бюлент Коркмаз<sup class="reference">[3]</sup></td>'
            '<td><p>1987</p><p>2005</p></td></tr>\n'
            '<tr><td><ul><li>а</li><li>б</li></ul></td><td rowspan="2">x<table class="wikitable">'
            '<tr><td>Вложенная</td></tr></table></td></tr></tbody></table>\n'
            '<p>После таблицы.</p>\n'
            '<table class="infobox"><tr><td>Инфобокс</td></tr></table>'
            '<table class="wikitable ts-Климат_местности"><tr><td>Климат</td></tr></table>'
            '<table><tr><td>Вёрстка</td><td>двух колонок</td></tr></table>'
            '<table class="ts-col-begin"><tr><td><p>Левая колонка.</p></td>'
            '<td><p>Правая колонка.</p></td></tr></table>'
            f'<table class="wikitable sortable">{rows}</table>'
            '</div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertIn(
            'Рекордсмены:\n\n' + TABLE_START + TABLE_CAPTION + 'Игры'
            + TABLE_ROW + TABLE_HEADER_CELL + '#' + TABLE_HEADER_CELL + '2,1' + BLOCK_ATTR_SEP + 'Футболист'
            + TABLE_ROW + TABLE_CELL + '1' + TABLE_CELL + 'Бюлент Коркмаз'
            + TABLE_CELL + '1987 2005'
            + TABLE_ROW + TABLE_CELL + '• а • б' + TABLE_CELL + '1,2' + BLOCK_ATTR_SEP + 'x'
            + TABLE_END + '\n\nПосле таблицы.',
            cleaned,
        )
        for dropped in ('Вложенная', 'Инфобокс', 'Климат', 'Вёрстка', '[3]'):
            self.assertNotIn(dropped, cleaned)
        # A column layout table is transparent: its cells are paragraphs.
        self.assertIn('После таблицы.\n\nЛевая колонка.\n\nПравая колонка.', cleaned)
        # A long table keeps its first rows only.
        self.assertIn('Строка 0', cleaned)
        self.assertNotIn('Строка 59', cleaned)
        self.assertEqual(cleaned.count(TABLE_START), cleaned.count(TABLE_END))

    def test_html_extract_ignores_hidden_sort_keys_in_cast_table(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import TABLE_CELL, TABLE_ROW

        html = (
            '<table class="wikitable sortable"><tr><th>Актёр</th><th>Роль</th></tr>'
            '<tr><td>Мэттью Макконахи</td><td><span style="display:none">'
            'Джозеф «Куп» Купер</span> Джозеф «Куп» Купер</td></tr>'
            '<tr><td>Маккензи Фой</td><td><span style="color:red; DISPLAY: none !important">'
            'Мёрф</span> дочь Купера Мёрф в возрасте 10 лет</td></tr>'
            '<tr><td>Билл Ирвин</td><td><span hidden>ТАРС</span> ТАРС (голос)</td></tr>'
            '</table>'
        )
        cleaned = clean_wiki_extract(_html_extract_to_text(html))

        self.assertIn(TABLE_ROW + TABLE_CELL + 'Мэттью Макконахи'
                      + TABLE_CELL + 'Джозеф «Куп» Купер', cleaned)
        self.assertIn(TABLE_ROW + TABLE_CELL + 'Маккензи Фой'
                      + TABLE_CELL + 'дочь Купера Мёрф в возрасте 10 лет', cleaned)
        self.assertIn(TABLE_ROW + TABLE_CELL + 'Билл Ирвин'
                      + TABLE_CELL + 'ТАРС (голос)', cleaned)
        self.assertNotIn('Мёрф дочь Купера', cleaned)
        self.assertEqual(cleaned.count('Джозеф «Куп» Купер'), 1)

    def test_html_extract_keeps_collapsed_blocks_and_code_listings(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import (
            BLOCK_ATTR_SEP,
            CODE_END,
            CODE_START,
            DETAILS_END,
            DETAILS_START,
            DETAILS_SUMMARY_END,
        )

        raw = (
            '<div class="mw-parser-output"><p>Народы:</p>'
            '<div class="mw-collapsible mw-collapsed ts-Скрытый&#95;блок">'
            '<div class="ts-Скрытый&#95;блок-title">Список<sup class="reference">[55]</sup>'
            '<div class="mw-collapsible-toggle-placeholder"></div></div>'
            '<div class="mw-collapsible-content">\n<p>Россия: Алтай.</p>\n'
            '<ul><li>один</li>\n<li>два</li></ul>\n</div></div>\n'
            '<div class="mw-collapsible ts-Скрытый&#95;блок"><div class="ts-Скрытый&#95;блок-title">'
            'Открытый</div><div class="mw-collapsible-content"><p>Текст.</p></div></div>\n'
            '<p>Пример:</p>\n'
            '<div class="mw-highlight mw-highlight-lang-python" dir="ltr"><pre><span></span>'
            '<span class="k">def</span> f(x):\n'
            '    print(x[1])  # (см. {выше})\n</pre></div>\n'
            '<p>Конец.</p></div>'
        )

        cleaned = clean_wiki_extract(_html_extract_to_text(raw))
        self.assertIn(
            'Народы:\n\n' + DETAILS_START + 'Список' + DETAILS_SUMMARY_END
            + '\n\nРоссия: Алтай.\n\n• один • два' + DETAILS_END + '\n\n'
            + DETAILS_START + 'open' + BLOCK_ATTR_SEP + 'Открытый' + DETAILS_SUMMARY_END
            + '\n\nТекст.' + DETAILS_END,
            cleaned,
        )
        # The listing keeps its brackets, parentheses and indentation.
        self.assertIn(
            'Пример:\n\n' + CODE_START + 'def f(x):     print(x[1])  # (см. {выше})'
            + CODE_END + '\n\nКонец.',
            cleaned,
        )

    def test_block_markers_become_block_tokens_for_the_client(self):
        from games.puzzles.censorly.text.tokenize import (
            BLOCK_ATTR_SEP,
            CODE_END,
            CODE_START,
            DETAILS_END,
            DETAILS_START,
            DETAILS_SUMMARY_END,
            QUOTE_END,
            QUOTE_START,
            TABLE_CELL,
            TABLE_END,
            TABLE_ROW,
            TABLE_START,
            reconstruct_body_text,
            tokenize_text,
        )

        text = (
            'Текст.\n\n' + TABLE_START + TABLE_ROW + TABLE_CELL + '2,3' + BLOCK_ATTR_SEP + 'Хакан'
            + TABLE_END + '\n\n' + DETAILS_START + 'open' + BLOCK_ATTR_SEP + 'Список'
            + DETAILS_SUMMARY_END + '\n\nРоссия.' + DETAILS_END + '\n\n'
            + QUOTE_START + CODE_START + 'print(x)' + CODE_END + QUOTE_END
        )
        tokens = tokenize_text(text)
        blocks = [tok for tok in tokens if tok['kind'] == 'block']
        self.assertEqual(
            [tok['block'] for tok in blocks],
            ['table_start', 'row', 'cell', 'table_end', 'details_start', 'summary_end',
             'details_end', 'code_start', 'code_end'],
        )
        self.assertEqual((blocks[2]['colspan'], blocks[2]['rowspan']), (2, 3))
        self.assertTrue(blocks[4]['open'])
        self.assertTrue(blocks[-1]['in_quote'])
        self.assertEqual(reconstruct_body_text(tokens), text)
        self.assertIn('print', [tok['surface'] for tok in tokens if tok['kind'] == 'content'])

        payload = build_puzzle_payload(wiki_title='Тест', body_text=text)
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        public = [tok for tok in view['body_tokens'] if tok['kind'] == 'block']
        self.assertEqual(
            public[2],
            {'id': public[2]['id'], 'kind': 'block', 'block': 'cell', 'colspan': 2, 'rowspan': 3,
             'text': '', 'revealed': True},
        )
        # Markers never reach the client as text.
        self.assertFalse(any(
            '﷐' <= char <= '﷯'
            for tok in view['body_tokens'] for char in str(tok.get('text') or '')
        ))

    def test_html_extract_writes_sup_and_sub_as_unicode_scripts(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        raw = (
            '<p>Масса 4,6×10<sup>18</sup> кг, H<sub>2</sub>O, 10<sup>−3</sup>, '
            'ион O<span style="display:inline-block;font-size:80%">−<br />3</span>, '
            'x<span style="display: inline-block">а<br />б</span>, '
            'XIX<sup>й</sup>, a<sub>max</sub><sup class="reference"><a>[1]</a></sup>.</p>'
        )

        self.assertEqual(
            _html_extract_to_text(raw),
            'Масса 4,6×10¹⁸ кг, H₂O, 10⁻³, ион O₃⁻, xа б, XIXй, aₘₐₓ.',
        )

    def test_html_extract_drops_script_font_help_marks(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        raw = (
            '<p>Жёлтое море (кор. <span class="script-korean">황해'
            '<a href="/wiki/Хангыль" title="Хангыль"><sup>?</sup></a></span>, '
            '<span class="script-korean">黃海<a href="/wiki/Ханча" title="Ханча">'
            '<sup>?</sup></a></span> <i>хванхэ</i>)</p>'
        )

        self.assertEqual(
            _html_extract_to_text(raw),
            'Жёлтое море (кор. 황해, 黃海 хванхэ)',
        )

    def test_html_extract_drops_arabic_script_tail(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            '<p>Омар (перс. <span lang="fa" dir="rtl">'
            'نیشابور\ufeeF</span>&#8206;), поэт.</p>'
        )
        text = _html_extract_to_text(raw)
        self.assertNotIn('\ufeeF', text)
        self.assertIn('نیشابور', text)
        surfaces = [
            tok['surface'] for tok in tokenize_text('نیشابور\ufeeF), более')
            if tok['kind'] != 'space'
        ]
        self.assertEqual(surfaces, ['نیشابور', '),', 'более'])

    def test_presentation_forms_hide_and_the_miyazaki_glyph_stays_itself(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text
        from games.puzzles.censorly.text.tokenize import tokenize_text

        text = _html_extract_to_text('<p>араб. \ufe8d, араб. \ufe8f.</p>')
        self.assertNotIn('\ufe8d', text)
        self.assertIn('ا', text)
        self.assertIn('ب', text)

        def kinds(raw):
            return [
                (tok['kind'], tok['surface'])
                for tok in tokenize_text(raw)
                if tok['kind'] != 'space'
            ]

        self.assertEqual(kinds('араб. \ufe8d, араб. \ufe8f.'), [
            ('content', 'араб'), ('punct', '.'), ('content', 'ا'), ('punct', ','),
            ('content', 'араб'), ('punct', '.'), ('content', 'ب'), ('punct', '.'),
        ])
        # U+FA11 does not decompose: the article contrasts 﨑 with 崎.
        self.assertEqual(kinds('иероглифами 宮\ufa11, но \ufa11 часто заменяется 崎.'), [
            ('content', 'иероглифами'), ('content', '宮\ufa11'), ('punct', ','),
            ('stop', 'но'), ('content', '\ufa11'), ('content', 'часто'),
            ('content', 'заменяется'), ('content', '崎'), ('punct', '.'),
        ])
        self.assertEqual(kinds('до 20 µas и 80 ºC, 2ª ed.'), [
            ('stop', 'до'), ('content', '20'), ('punct', 'µ'), ('content', 'as'),
            ('stop', 'и'), ('content', '80'), ('punct', 'º'), ('content', 'C'),
            ('punct', ','), ('content', '2'), ('punct', 'ª'), ('content', 'ed'),
            ('punct', '.'),
        ])

    def test_html_extract_drops_wikidata_more_sources_mark(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        raw = (
            '<p>Мбаппе (род. <span class="nowrap">20 декабря 1998</span>'
            '<sup><a class="extiw" href="https://www.wikidata.org/wiki/Q21621995">[…]</a></sup>, '
            'Париж). Он сказал: «Я […] играю».</p>'
        )

        self.assertEqual(
            _html_extract_to_text(raw),
            'Мбаппе (род. 20 декабря 1998, Париж). Он сказал: «Я […] играю».',
        )

    def test_html_extract_drops_source_notes_and_duplicate_coordinates(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        raw = (
            '<p>Ангелов<sup class="reference"><a>[18]</a></sup>&#160;'
            '<small class="ref-info">(недоступная ссылка)</small>. '
            'Посадка: <span class="coordinates"><span class="geo-geo-dms">'
            '<span class="geo-dms">68°13′08″&#160;с.&#160;ш. 125°44′57″&#160;з.&#160;д.</span>'
            '<span class="geo-multi-punct">&#xfeff; / &#xfeff;</span>'
            '<span class="geo-dec">68,2188°&#160;с.&#160;ш. 125,7492°&#160;з.&#160;д.'
            '<span style="display:none">&#xfeff; / <span class="geo">68.2188; -125.7492</span></span>'
            '</span></span></span>.</p>'
        )

        self.assertEqual(
            clean_wiki_extract(_html_extract_to_text(raw)),
            'Ангелов. Посадка: 68°13′08″\xa0с.\xa0ш. 125°44′57″\xa0з.\xa0д.',
        )

    def test_clean_extract_closes_separators_left_by_pronunciation(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        raw = (
            '<p><b>Apple Inc</b> (<small>МФА:</small> <span class="IPA"><a>[ˈæp(ə)l]</a></span>, «Эппл»)'
            '&#160;— корпорация. <b>Берлин</b> (нем.&#160;Berlin <span class="IPA"><a>[bɛɐ̯ˈliːn]</a></span>, '
            '<span class="noexcerpt">слушать</span>). <b>Пастер</b> (фр.&#160;Louis Pasteur&#8203;; 1822).</p>'
        )

        self.assertEqual(
            clean_wiki_extract(_html_extract_to_text(raw)),
            'Apple Inc («Эппл»)\xa0— корпорация. Берлин (нем.\xa0Berlin). Пастер (фр.\xa0Louis Pasteur; 1822).',
        )

    def test_clean_extract_drops_unclassed_editorial_notes_and_lead_ipa_runs(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        self.assertEqual(
            clean_wiki_extract(
                'Торо́нто (англ.\xa0Toronto [təˈrɒntoʊ], местн. [təˈrɒnoʊ], [ˈtrɒnoʊ], [-nə])'
                '\xa0— город.\n\nУдаряли восемь человек[источник не указан 31 день]. '
                'Харвуд, 1992[нет в источнике]. Он сказал: «[что] так»'
            ),
            'Торо́нто (англ.\xa0Toronto)\xa0— город.\n\nУдаряли восемь человек. '
            'Харвуд, 1992. Он сказал: «[что] так»',
        )

    def test_phonos_button_keeps_its_word_and_drops_a_generic_label(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        def button(label):
            return (
                '<span class="ext-phonos"><span class="noexcerpt ext-phonos-PhonosButton">'
                '<a role="button"><span class="oo-ui-iconElement-icon"></span>'
                f'<span class="oo-ui-labelElement-label"><i>{label}</i></span></a></span>'
                '<sup class="ext-phonos-attribution noexcerpt"><a>о файле</a></sup></span>'
            )

        self.assertEqual(
            _html_extract_to_text(
                f'<p>Швеция (швед. {button("Sverige")}), Берлин (нем. Berlin {button("произношение")}), '
                f'Месси (исп. Messi{button("(слушать)")}).</p>'
            ),
            'Швеция (швед. Sverige), Берлин (нем. Berlin ), Месси (исп. Messi).',
        )

    def test_clean_extract_drops_lead_transcriptions_and_their_orphan_labels(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        self.assertEqual(
            clean_wiki_extract(
                'Сталлоне (англ. Stallone /stəˈloʊn/; итал. [stalˈloːne]; род. 1946), '
                'Сан-Хосе (англ. San José, [ˌsæn hoʊˈzeɪ], [ˌsæn hoʊˈseɪ]; исп. [saŋ xoˈse]), '
                'Терон (англ. Theron, МФА (афр.) [ʃɐrˈlis], МФА (англ.) [ʃɑrˈliːz]; род. 1975), '
                'Тулуза (фр. Toulouse, местн. [tuˈluzə], окс. Tolosa), '
                'Карпаты (пол., словац. и чеш. Karpaty), основан в 1934 г. (с 1934 г.).'
                '\n\nВ формуле dθ/dt /β не транскрипция.'
            ),
            'Сталлоне (англ. Stallone; род. 1946), Сан-Хосе (англ. San José), '
            'Терон (англ. Theron; род. 1975), Тулуза (фр. Toulouse, окс. Tolosa), '
            'Карпаты (пол., словац. и чеш. Karpaty), основан в 1934 г. (с 1934 г.).'
            '\n\nВ формуле dθ/dt /β не транскрипция.',
        )

    def test_paragraph_without_full_stop_stays_apart_from_a_capitalized_one(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def clean(html):
            return clean_wiki_extract(_html_extract_to_text(html))

        self.assertEqual(
            clean('<p>Организмов (К. Харвуд, 1992)</p><p>Геном представлен.</p>'),
            'Организмов (К. Харвуд, 1992)\n\nГеном представлен.',
        )
        self.assertEqual(clean('<p>Сила равна,</p><p>Эйлеру.</p>'), 'Сила равна, Эйлеру.')
        self.assertEqual(clean('<p>где</p><p>x — длина.</p>'), 'где x — длина.')

    def test_nuclide_prescripts_after_a_plus_keep_the_space(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        self.assertEqual(
            clean_wiki_extract(r'{\displaystyle {}^{7}_{3}Li+p\to {}^{4}_{2}He+{}^{4}_{2}He}'),
            '⁷₃Li + p → ⁴₂He + ⁴₂He',
        )
        self.assertEqual(clean_wiki_extract(r'{\displaystyle a\stackrel{def}{=} b}'), 'a =ᵈᵉᶠ b')

    def test_capital_units_after_numbers_open_from_the_unit_name_and_the_letter(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Ток 1 А, напряжение 0,6 В для диода, 4 К, а план Б.')
        letters = {
            tok['surface']: tok['lemma'] for tok in tokens
            if tok['kind'] == 'content' and tok['surface'].isalpha() and len(tok['surface']) == 1
        }
        self.assertEqual(letters, {
            'А': '__censorly_ampere_unit__', 'В': '__censorly_volt_unit__',
            'К': '__censorly_kelvin_unit__', 'Б': '__censorly_initial_б__',
        })
        for guess, lemma in (('ампер', 'А'), ('вольт', 'В'), ('кельвин', 'К'), ('в', 'В')):
            with self.subTest(guess):
                self.assertEqual(matching_lemmas(tokens, guess), {letters[lemma]})

    def test_fetch_article_keeps_a_saved_revision_on_disk(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from games.puzzles.censorly.article.wiki import fetch_article

        body = '<p>' + 'Текст статьи о предмете. ' * 40 + '</p>'
        response = mock.Mock()
        response.json.return_value = {'parse': {'title': 'Предмет', 'pageid': 7, 'revid': 42, 'text': body}}
        session = mock.Mock()
        session.get.return_value = response
        with tempfile.TemporaryDirectory() as cache:
            first = fetch_article('Предмет', revid=42, session=session, html_cache_dir=Path(cache))
            second = fetch_article('Предмет', revid=42, session=session, html_cache_dir=Path(cache))
            self.assertTrue((Path(cache) / '42.json.gz').exists())
        self.assertEqual(session.get.call_count, 1)
        self.assertEqual(first.extract, second.extract)

    def test_time_units_after_numbers_open_from_the_full_word(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Скорость 9,69 км/с, 60 км/ч и 3 ч 20 мин, период 36 с.')
        units = [(tok['surface'], tok['initially_open']) for tok in tokens if tok.get('context_reading')]
        self.assertEqual(
            units, [('с', False), ('ч', False), ('ч', False), ('мин', False), ('с', False)],
        )
        for guess, opened in (('секунда', 2), ('час', 2), ('минута', 1)):
            with self.subTest(guess):
                lemmas = matching_lemmas(tokens, guess)
                self.assertEqual(sum(tok['lemma'] in lemmas for tok in tokens), opened)
        # The preposition and the plural of «мина» stay what they are.
        plain = tokenize_text('в 2010 с помощью; заложили 5 мин были обезврежены')
        self.assertEqual(
            {tok['surface']: tok['lemma'] for tok in plain if tok['surface'] in {'с', 'мин'}},
            {'с': 'с', 'мин': 'мина'},
        )

    def test_stress_marks_are_hidden_until_the_word_opens(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.text.tokenize import tokenize_text

        body = tokenize_text('Ни́гер, также Ниге́р.')
        nigers = [tok for tok in body if tok['kind'] == 'content']
        self.assertEqual([tok['surface'] for tok in nigers], ['Нигер', 'Нигер'])
        self.assertEqual({tok['lemma'] for tok in nigers}, {'нигер'})
        payload = {'title_tokens': tokenize_text('Нигер', in_title=True), 'body_tokens': body}

        def shown(view):
            return [
                (tok.get('text'), tok.get('length')) for tok in view['body_tokens']
                if tok.get('kind') == 'content'
            ]

        self.assertEqual(shown(build_public_view(payload)), [(None, 5), (None, 5)])
        self.assertEqual(
            shown(build_public_view(payload, revealed_lemmas=['нигер'])),
            [('Ни́гер', 5), ('Ниге́р', 5)],
        )

    def test_html_extract_drops_editorial_and_dead_link_notes(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text

        raw = (
            '<p>Книга считается<sup class="ts-fix-template">&#91;<i><a>кем?</a></i>&#93;</sup> '
            'лучшей. Тиндализация<sup class="reference"><a>[21]</a></sup>&#160;'
            '<small class="ref-info">(недоступная ссылка)</small>&#32;'
            '<small>Проверено 27 марта 2026.</small>. Токсин.</p>'
        )

        self.assertEqual(
            _html_extract_to_text(raw), 'Книга считается лучшей. Тиндализация. Токсин.',
        )

    def test_mathml_keeps_negated_relations_degrees_and_reaction_arrows(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        def render(mathml):
            # In a sentence, so the formula is not a display formula of its own.
            text = clean_wiki_extract(_html_extract_to_text(f'<p>Ф <math>{mathml}</math> к</p>'))
            return text.removeprefix('Ф ').removesuffix(' к')

        # «=» with a combining long solidus overlay is «≠», not «=».
        self.assertEqual(render('<mrow><mi>a</mi><mo>=\u0338</mo><mn>0</mn></mrow>'), 'a ≠ 0')
        # A condition over a reaction arrow reads as in \overset.
        self.assertEqual(
            render(
                '<mrow><mi>A</mi><mover><mo>→</mo><msup><mi>t</mi><mo>∘</mo></msup></mover>'
                '<mi>B</mi></mrow>'
            ),
            'A → (t°) B',
        )
        # mhchem prints a phantom-only script before the real one.
        self.assertEqual(
            render(
                '<mrow><mi>p</mi><mo>⟶</mo>'
                '<msubsup><mrow><mphantom><mi>A</mi></mphantom></mrow>'
                '<mphantom><mn>2</mn></mphantom><mphantom><mn>3</mn></mphantom></msubsup>'
                '<msubsup><mrow></mrow><mn>2</mn><mn>3</mn></msubsup><mi>H</mi><mi>e</mi></mrow>'
            ),
            'p ⟶ ³₂He',
        )
        # A bar over a bold vector letter stays on the letter.
        self.assertEqual(render('<mrow><mover><mi>𝐡</mi><mo>‾</mo></mover></mrow>'), '𝐡¯')

    def test_tex_degree_superscript_is_the_degree_sign(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        self.assertEqual(clean_wiki_extract(r'{\displaystyle \beta = 30^{\circ}}'), 'β = 30°')

    def test_tex_colon_and_lines_over_and_under_groups(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        cases = {
            r'{\displaystyle H_{0}\colon M_{1}=M_{2}}': 'H₀: M₁ = M₂',
            r'{\displaystyle j={\overline {1,(N+1)}}}': 'j = ‾(1,(N + 1))',
            r'{\displaystyle z\in {\overline {\mathbb {C} }}}': 'z ∈ ℂ¯',
            r'{\displaystyle {\underline {x}}}': 'x\u0332',
            r'{\displaystyle G_{({\underline {5-\infty }})}}': 'G₍(_(5 −∞))₎',
        }
        for tex, expected in cases.items():
            with self.subTest(tex):
                self.assertEqual(clean_wiki_extract(tex), expected)

    def test_root_article_html_extract_preserves_real_list_items(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw_html = _load_censorly_testdata('root_functions_extract.html')
        marked = _html_extract_to_text(raw_html)
        self.assertIn('== Основные функции корня ==', marked)
        self.assertIn(
            '* Закрепление растения в субстрате.\n'
            '* Всасывание, проведение воды и минеральных веществ.\n'
            '* Запас питательных веществ в главном корне.',
            marked,
        )

        cleaned = clean_wiki_extract(marked)
        self.assertIn(
            '• Закрепление растения в субстрате.\u2028'
            '• Всасывание, проведение воды и минеральных веществ.\u2028'
            '• Запас питательных веществ в главном корне.',
            cleaned,
        )
        tokens = tokenize_text(cleaned)
        self.assertEqual(
            sum(1 for token in tokens if token['kind'] == 'space' and '\u2028' in token['surface']),
            5,
        )

    def test_html_extract_drops_empty_list_items_and_terms(self):
        from games.puzzles.censorly.article.wiki import _html_extract_to_text, clean_wiki_extract

        # «Компьютерная мышь»: stray `*` lines and a bare `;` render as
        # <li class="mw-empty-elt"> and an empty <dt>.
        html = (
            '<dl><dt>Достоинства</dt></dl>'
            '<ul><li>Низкая цена;</li>\n<li>Высокая точность.</li>\n'
            '<li class="mw-empty-elt"></li>\n<li class="mw-empty-elt"></li></ul>\n'
            '<dl><dt></dt>\n<dt>Недостатки</dt></dl>'
            '<ul><li>Нужна ровная поверхность.</li></ul>'
        )

        self.assertEqual(
            clean_wiki_extract(_html_extract_to_text(html)),
            'Достоинства\u2028'
            '• Низкая цена;\u2028'
            '• Высокая точность.\n\n'
            'Недостатки\u2028'
            '• Нужна ровная поверхность.',
        )

    def test_wikipedia_bullet_lists_keep_each_item_on_its_own_line(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        # Snapshot-shaped extract from «Корень»: TextExtracts emits each wiki
        # bullet as a line, but prose line wraps should still collapse.
        raw = (
            'Обычный абзац, перенесённый\n'
            'на следующую строку.\n\n'
            '* Закрепление растения в субстрате.\n'
            '* Всасывание, проведение воды и минеральных веществ.\n'
            '* Запас питательных веществ в главном корне.\n'
            'Следующий абзац начинается здесь.'
        )

        cleaned = clean_wiki_extract(raw)
        self.assertEqual(
            cleaned,
            'Обычный абзац, перенесённый на следующую строку.\n\n'
            '• Закрепление растения в субстрате.\u2028'
            '• Всасывание, проведение воды и минеральных веществ.\u2028'
            '• Запас питательных веществ в главном корне.\n'
            'Следующий абзац начинается здесь.',
        )
        tokens = tokenize_text(cleaned)
        self.assertEqual(
            sum(1 for token in tokens if token['kind'] == 'space' and '\n' in token['surface']),
            2,
        )

    def test_wikipedia_ordered_nested_and_definition_lists_are_formatted(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            '# Первый пункт\n'
            '## Вложенный пункт\n'
            '# Второй пункт\n\n'
            '* Внешний пункт\n'
            '** Вложенный пункт\n'
            '; Термин\n'
            ': его определение'
        )

        self.assertEqual(
            clean_wiki_extract(raw),
            '1. Первый пункт\u2028'
            '  1. Вложенный пункт\u2028'
            '2. Второй пункт\n\n'
            '• Внешний пункт\u2028'
            '  • Вложенный пункт\u2028'
            'Термин — его определение',
        )

    def test_wikipedia_mixed_markers_and_wrapped_list_items_are_bounded(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            '*# Смешанный нумерованный подпункт\n'
            '*# Следующий подпункт\n'
            '#* Вложенный маркированный пункт\n'
            '# Возврат к верхнему уровню\n'
            '* Очень\n'
            'длинное продолжение того же пункта.\n'
            'Следующий абзац начинается отдельно.\n'
            '********* Чрезмерная вложенность'
        )

        self.assertEqual(
            clean_wiki_extract(raw),
            '  1. Смешанный нумерованный подпункт\u2028'
            '  2. Следующий подпункт\u2028'
            '  • Вложенный маркированный пункт\u2028'
            '1. Возврат к верхнему уровню\u2028'
            '• Очень длинное продолжение того же пункта.\n'
            'Следующий абзац начинается отдельно.\n'
            '          • Чрезмерная вложенность',
        )

    def test_lead_editorial_notes_remain_separate_paragraphs(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        # ru.wikipedia.org snapshots: Троянский конь (page 85276,
        # revision 154264746) and Дона (page 8582684, revision 151083100).
        extracts = [
            (
                'Это статья по античной мифологии. По вредоносным компьютерным '
                'программам см. Троянская программа\n\n'
                'Троянский конь — в древнегреческой мифологии огромный '
                'деревянный конь, с постройкой которого связан один из '
                'финальных эпизодов Троянской войны.'
            ),
            (
                'Дона — многозначный термин:\n\n'
                'Дона — одно из названий лекарства Глюкозамин.\n'
                'Дона — город в Германии, в федеральной земле Саксония.'
            ),
        ]

        for raw in extracts:
            with self.subTest(first_paragraph=raw.splitlines()[0]):
                cleaned = clean_wiki_extract(raw)
                self.assertIn('\n\n', cleaned)
                self.assertEqual(cleaned.count('\n'), 2)

        # Ordinary internal line wraps still join into continuous prose.
        self.assertEqual(
            clean_wiki_extract('Обычное предложение\n\nпродолжается здесь.'),
            'Обычное предложение продолжается здесь.',
        )

    def test_ramanujan_wikipedia_extract_keeps_the_display_formula_on_one_line(self):
        from games.puzzles.censorly.article.wiki import _trim_extract, clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        # Snapshot from ru.wikipedia.org, page 366175, revision 151975208.
        # TextExtracts includes a vertical MathML fallback and canonical TeX.
        raw = _load_censorly_testdata('ramanujan_first_formula_extract.txt')
        cleaned = clean_wiki_extract(raw)

        expected_formula = (
            '1 + 1/(1 · 3) + 1/(1 · 3 · 5) + 1/(1 · 3 · 5 · 7) + '
            '1/(1 · 3 · 5 · 7 · 9) +… + 1/(1 + 1/(1 + 2/(1 + '
            '3/(1 + 4/(1 + 5/(1 +…)))))) = √((e · π)/2).'
        )
        self.assertIn(expected_formula, cleaned)
        self.assertNotIn('1\n +\n', cleaned)
        self.assertNotIn('\n\n', cleaned)
        self.assertEqual(cleaned.count('\n'), 1)

        marked, _truncated = _trim_extract(raw, mark_formulas=True)
        formula = expected_formula
        self.assertIn(f'{FORMULA_START}{formula}{FORMULA_END}', marked)
        # The formula is tokenized like text: its numbers are words to guess.
        tokens = tokenize_text(marked)
        self.assertIn(formula, ''.join(token.get('display') or token['surface'] for token in tokens))
        self.assertIn('π', [token['surface'] for token in tokens if token['kind'] == 'content'])

    def test_display_matrix_keeps_its_brackets(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \begin{pmatrix} a & b \\ c & d \end{pmatrix}}'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)
        expected = '(a b; c d)'

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_piecewise_formula_with_strict_inequality_renders_readably(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \begin{cases}0&x<0,\\1&x>0.\end{cases}}'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)
        expected = '{0 x < 0; 1 x > 0.'

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_strict_comparison_spacing_does_not_change_arrow_rendering(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle x->0}'

        self.assertEqual(clean_wiki_extract(raw), 'x → 0')

    def test_tex_relations_and_arrows_get_readable_spacing(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle x\to0; y\in A; A\cup B}'

        self.assertEqual(clean_wiki_extract(raw), 'x → 0; y ∈ A; A ∪ B')

    def test_less_common_greek_and_empty_set_symbols_are_rendered(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \varkappa+\digamma+\Digamma+\varnothing+\nexists+\nparallel}'

        self.assertEqual(clean_wiki_extract(raw), 'ϰ + ϝ + Ϝ + ∅ + ∄ + ∦')

    def test_text_wrappers_keep_underscores_and_unescape_tex_punctuation(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \text{H_2 \& CO_2, 50\%} + x}'

        self.assertEqual(clean_wiki_extract(raw), 'H_2 & CO_2, 50% + x')

    def test_negative_thin_space_does_not_leave_a_regular_space(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle a \! b + c\, d}'

        self.assertEqual(clean_wiki_extract(raw), 'ab + c d')

    def test_overset_and_underset_render_as_scripts(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            r'{\displaystyle \underset{x\to0}{\lim} f(x); '
            r'\overset{!}{=}}'
        )

        self.assertEqual(clean_wiki_extract(raw), 'lim₍x → 0₎ f(x); =^{!}')

    def test_overbrace_and_underbrace_keep_their_direction_and_annotations(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = (
            r'{\displaystyle \overbrace{a+b}^{n}; '
            r'\underbrace{x+y}_{0}}'
        )
        cleaned = clean_wiki_extract(raw, mark_formulas=True)
        expected = '⏞(a + b)ⁿ; ⏟(x + y)₀'

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_stackrel_and_modular_notation_render_readably(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        formulas = (
            (r'{\displaystyle x \stackrel{def}{=} y}', 'x =ᵈᵉᶠ y'),
            (r'{\displaystyle a\equiv b\pmod{m}}', 'a ≡ b (mod m)'),
            (r'{\displaystyle a\bmod m}', 'a mod m'),
        )
        for raw, expected in formulas:
            with self.subTest(expected=expected):
                cleaned = clean_wiki_extract(raw, mark_formulas=True)
                self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
                tokens = tokenize_text(cleaned)
                self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_disproportionation_oxidation_states_and_temperature(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        # Exact TeX from the saved Wikipedia revision 129889729.
        raw = (
            r'{\displaystyle 4{\mbox{K}}{\stackrel {+5}{\mbox{Cl}}}{\mbox{O}}_{3}'
            r'~{\stackrel {t^{\circ }}{\rightarrow }}~{\mbox{K}}'
            r'{\stackrel {-1}{\mbox{Cl}}}+3{\mbox{K}}'
            r'{\stackrel {+7}{\mbox{Cl}}}{\mbox{O}}_{4}}'
        )
        expected = '4KCl⁺⁵O₃ → (t°) KCl⁻¹ + 3KCl⁺⁷O₄'

        cleaned = clean_wiki_extract(raw, mark_formulas=True)
        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)
        self.assertNotIn('^', [token['surface'] for token in tokens])
        self.assertEqual([token['id'] for token in tokens], list(range(len(tokens))))

        ion_raw = (
            r'{\displaystyle 3{\stackrel {0}{\mbox{I}}}_{2}'
            r'+6{\mbox{OH}}^{{}-{}}~\rightarrow '
            r'~{5}{\stackrel {-1}{\mbox{I}}}{}^{{}-{}}'
            r'+{}\stackrel {+5}{\mbox{I}}{\mbox{O}}_{3}^{{}-{}}'
            r'+{3}{{\mbox{H}}_{2}}{\mbox{O}}}'
        )
        ion_expected = '3I⁰₂ + 6OH⁻ → 5I⁻¹⁻ + I⁺⁵O₃⁻ + 3H₂O'
        self.assertEqual(
            clean_wiki_extract(ion_raw, mark_formulas=True),
            f'{FORMULA_START}{ion_expected}{FORMULA_END}',
        )

    def test_formula_charges_keep_their_digits_and_sign_together(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        # Zn{}^{2+} and SO{}_{4}{}^{2-} occur in the saved electrolysis extract.
        raw = r'{\displaystyle Zn{}^{2+}+SO{}_{4}{}^{2-}+\stackrel{+5}{Cl}}'
        expected = 'Zn²⁺ + SO₄²⁻ + Cl⁺⁵'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        self.assertEqual(
            ''.join(tok.get('display') or tok['surface'] for tok in tokenize_text(cleaned)),
            expected,
        )

    def test_algebraic_superscript_keeps_operator_inside_index(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        # The Fourier article contains (2π)^{1+a}; spaces after TeX parsing
        # must not detach the + and a from its exponent.
        self.assertEqual(
            clean_wiki_extract(r'{\displaystyle (2\pi)^{1+a}+x^{n + 1}+y^{n m}}'),
            '(2π)¹⁺ᵃ + xⁿ⁺¹ + yⁿ ᵐ',
        )
        self.assertEqual(
            clean_wiki_extract(r'{\displaystyle e^{i\omega x}}'),
            'e^(iω x)',
        )

    def test_annotation_on_long_arrow_does_not_leak_tex(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        # Saved revision of «Изоморфизм» uses this exact arrow annotation.
        raw = (
            r'{\displaystyle \mathbb {R} [x]/(x^{2}+1)\ '
            r'{\stackrel {\cong }{\longrightarrow }}\ \mathbb {C} }'
        )
        self.assertEqual(clean_wiki_extract(raw), 'ℝ [x]/(x² + 1) ⟶ (≅) ℂ')

    def test_mathbb_number_sets_keep_double_struck_identity(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle x\in\mathbb{R}; \mathbb{N}; \mathbb{Z}; \mathbb{Q}; \mathbb{C}}'
        expected = 'x ∈ ℝ; ℕ; ℤ; ℚ; ℂ'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_mathbb_preserves_other_latin_letters_and_digits(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \mathbb{A}+\mathbb{a}+\mathbb{1}}'

        self.assertEqual(clean_wiki_extract(raw), '𝔸 + 𝕒 + 𝟙')

    def test_fraction_followed_by_an_atom_has_an_explicit_product_separator(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \frac{a}{b}x + \dfrac{c}{d}{y}}'

        self.assertEqual(
            clean_wiki_extract(raw),
            'a/b · x + c/d · y',
        )

    def test_primitive_fraction_followed_by_an_atom_has_separator(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle {a \over b}x}'

        self.assertEqual(clean_wiki_extract(raw), 'a/b · x')

    def test_fraction_followed_by_tex_symbol_or_formatted_atom_has_separator(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \frac{a}{b}\alpha + \frac{c}{d}\mathbf{x}}'

        self.assertEqual(
            clean_wiki_extract(raw),
            'a/b · α + c/d · x',
        )

    def test_mathbb_styles_each_character_in_multi_character_groups(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \mathbb{ABCxyz012}}'

        self.assertEqual(clean_wiki_extract(raw), '𝔸𝔹ℂ𝕩𝕪𝕫𝟘𝟙𝟚')

    def test_absolute_value_and_norm_delimiters_render_as_bars(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \lvert x\rvert; \lVert y\rVert}'
        expected = '|x|; ‖y‖'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_floor_and_ceiling_delimiters_render_without_inner_spaces(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \lceil x \rceil; \lfloor y \rfloor}'
        expected = '⌈x⌉; ⌊y⌋'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_array_column_specification_is_not_rendered_as_formula_text(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = r'{\displaystyle \begin{array}{|c|r|}a&b\\c&d\end{array}}'

        self.assertEqual(clean_wiki_extract(raw), 'a b; c d')

    def test_set_relation_formulas_are_marked_and_spaced(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        formulas = (
            (r'{\displaystyle x \in A}', 'x ∈ A'),
            (r'{\displaystyle x \notin A}', 'x ∉ A'),
            (r'{\displaystyle A \subseteq B}', 'A ⊆ B'),
            (r'{\displaystyle A \cup B}', 'A ∪ B'),
        )
        for raw, expected in formulas:
            with self.subTest(expected=expected):
                cleaned = clean_wiki_extract(raw, mark_formulas=True)
                self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
                tokens = tokenize_text(cleaned)
                self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_binomial_coefficient_is_rendered_as_combination_notation(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \binom{n}{k}}'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}C(n, k){FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), 'C(n, k)')

    def test_substack_rows_remain_grouped_in_sum_index(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = r'{\displaystyle \sum_{\substack{i=1\\i\ne j}} a_{ij}}'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)
        expected = '∑₍i = 1; i ≠ j₎ aᵢⱼ'

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_clean_wiki_extract_removes_unindented_chemistry_math_dump(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = _load_censorly_testdata('silver_math_raw.txt')
        cleaned = clean_wiki_extract(raw)

        self.assertIn('Ag + 2HNO', cleaned)
        self.assertIn('⟶', cleaned)
        self.assertIn('NO₂↑', cleaned)
        self.assertIn('H₂O', cleaned)
        self.assertNotIn('uparrow', cleaned)
        self.assertNotIn('\nA\ng\n+', cleaned)

    def test_parse_index_php_title_url(self):
        from games.puzzles.censorly.article.wiki import title_from_user_input
        title = title_from_user_input(
            'https://ru.wikipedia.org/w/index.php?title=%D0%9C%D0%BE%D1%81%D0%BA%D0%B2%D0%B0'
        )
        self.assertEqual(title, 'Москва')


class CensorlyRandomGameTests(TestCase):
    def test_used_titles_never_read_the_puzzle_payload(self):
        from games.puzzles.censorly.random_game import used_censorly_titles

        Task.objects.create(
            number='1', task_type=CENSORLY_TASK_TYPE, answer='  Ответ  ',
            tags={CENSORLY_TAGS_KEY: {'wiki_title': 'Ответ', 'body_tokens': ['…']}},
        )
        Task.objects.create(
            number='2', task_type=CENSORLY_TASK_TYPE, answer='Удалённое',
            is_removed=True,
        )
        Task.objects.create(number='3', task_type='default', answer='Другая задача')
        Task.objects.create(number='4', task_type=CENSORLY_TASK_TYPE, answer='')
        RandomCensorlyGame.objects.create(
            wiki_title='Случайная статья', share_hash='used-titles-1',
            task_group=TaskGroup.objects.create(label='censorly:random:used-titles'),
        )

        with self.assertNumQueries(2) as queries:  # random-game titles + one Task scan
            titles = used_censorly_titles()

        # ``tags`` holds the whole article: the scan must not touch it at all.
        self.assertNotIn('tags', queries.captured_queries[-1]['sql'])
        self.assertEqual(titles, {'Ответ', 'Случайная статья'})

    def test_invalid_fetched_article_does_not_abort_pool_scan(self):
        from unittest.mock import patch

        from games.puzzles.censorly.article.wiki import WikiArticle, WikiFetchError
        from games.puzzles.censorly.random_game import get_or_create_random_game

        expected = object()
        articles = [
            WikiArticle(title='Плохая статья', pageid=1, extract=''),
            WikiArticle(title='Хорошая статья', pageid=2, extract='body'),
        ]
        with patch('games.puzzles.censorly.article.admin.active_pool_titles', return_value=tuple(
            article.title for article in articles
        )), patch('games.puzzles.censorly.article.admin.pool_rows', return_value={
            article.title: {
                'title': article.title, 'topics': [], 'types': [],
                'difficulty': 'средне', 'enabled': True,
            }
            for article in articles
        }), patch('games.puzzles.censorly.random_game._get_game', return_value=object()), \
             patch('games.puzzles.censorly.random_game.fetch_article', side_effect=articles), \
             patch(
                 'games.puzzles.censorly.random_game._create_from_article',
                 side_effect=[WikiFetchError('нет угадываемых слов'), expected],
             ):
            result = get_or_create_random_game()

        self.assertIs(result, expected)

    def test_disambiguation_heuristic(self):
        from games.puzzles.censorly.article.wiki import _looks_like_disambiguation
        self.assertTrue(_looks_like_disambiguation(
            'Москва — многозначный термин. Существует несколько значений.'
        ))
        self.assertFalse(_looks_like_disambiguation(
            'Москва — столица России. Город на Москве-реке.'
        ))

    def test_trim_extract_caps_size(self):
        from games.puzzles.censorly.article.wiki import MAX_BODY_CHARS, _trim_extract
        big = ('абзац текста. ' * 5000)
        trimmed, truncated = _trim_extract(big)
        self.assertTrue(truncated)
        self.assertLessEqual(len(trimmed), MAX_BODY_CHARS)

    def test_trim_strips_tail_sections_and_orphan_heading(self):
        from games.puzzles.censorly.article.wiki import _trim_extract
        text = (
            'Вводный абзац про тему.\n\n'
            + ('Ещё текст. ' * 80)
            + '\n\n== История ==\n'
            + ('Исторический абзац. ' * 40)
            + '\n\n== Примечания ==\n'
            + '1. Сноска\n'
            + '== Ссылки ==\n'
            + '* https://example.com\n'
        )
        trimmed, _truncated = _trim_extract(text)
        self.assertNotIn('Сноска', trimmed)
        self.assertNotIn('example.com', trimmed)
        self.assertIn('Вводный абзац', trimmed)
        # Orphan heading at end of a long cut should not leave a bare section title.
        long_body = ('Лид абзац про климат региона. ' * 2000) + '\n\n== Климат ==\n'
        trimmed2, truncated2 = _trim_extract(long_body)
        self.assertTrue(truncated2)
        self.assertFalse(trimmed2.rstrip().endswith('Климат'))

    def test_trim_inside_a_formula_or_after_a_block_title_leaves_no_debris(self):
        from games.puzzles.censorly.article.wiki import MAX_BODY_CHARS, _trim_extract
        from games.puzzles.censorly.text.tokenize import (
            DETAILS_END,
            DETAILS_START,
            DETAILS_SUMMARY_END,
            FORMULA_END,
            FORMULA_START,
            tokenize_text,
        )

        prefix = 'Абзац. ' * ((MAX_BODY_CHARS - 12) // 7)
        tail = ' Хвост. ' * 400
        formula, _ = _trim_extract(prefix + FORMULA_START + 'x = 1 + 2. y = 3' + FORMULA_END + tail)
        self.assertTrue(formula.endswith(FORMULA_START + 'x = 1 + 2.'), formula[-20:])
        self.assertFalse(any(
            '\ufdd0' <= char <= '\ufdef' for tok in tokenize_text(formula) for char in tok['surface']
        ))
        details, _ = _trim_extract(
            prefix + DETAILS_START + 'Список' + DETAILS_SUMMARY_END + '\n\nОдин. Два.' + DETAILS_END + tail,
        )
        self.assertNotIn(DETAILS_START, details)

    def test_trim_drops_sections_left_empty_by_skipped_tables(self):
        from games.puzzles.censorly.article.wiki import _strip_empty_sections

        text = (
            'Лид.\n\n== Состав ==\n\n=== Основной ===\n\n=== В аренде ===\n\n'
            '== Форма ==\n\n=== Домашняя ===\n\nКрасная.\n\n'
            '== История ==\n\nТекст.\n\n== Награды =='
        )
        self.assertEqual(
            _strip_empty_sections(text),
            'Лид.\n\n== Форма ==\n\n=== Домашняя ===\n\nКрасная.\n\n== История ==\n\nТекст.',
        )
        self.assertEqual(_strip_empty_sections('== Только заголовок =='), '== Только заголовок ==')

    def test_trim_keeps_literary_review_section(self):
        from games.puzzles.censorly.article.wiki import _trim_extract
        text = (
            'Лид статьи.\n\n'
            + ('Текст. ' * 50)
            + '\n\n== Литературный обзор ==\n'
            + 'Обзор книг.\n'
        )
        trimmed, _truncated = _trim_extract(text)
        self.assertIn('Обзор книг', trimmed)
        self.assertIn('Литературный обзор', trimmed)

    def test_clean_wiki_extract_renders_math_displaystyle_dumps(self):
        """TextExtracts MathML glyph lines collapse to readable tokenizable TeX."""
        from games.puzzles.censorly.article.wiki import _trim_extract, clean_wiki_extract

        # Shape mirrors ruwiki «Магнетизм» / TextExtracts math dumps.
        dirty = (
            'Магнитное поле с микроскопической напряжённостью h описывается '
            'системой из двух уравнений (СГС):\n'
            '\n'
            '  \n'
            '    \n'
            '      \n'
            '        div\n'
            '        \u2061\n'
            '        \n'
            '          h\n'
            '        \n'
            '        =\n'
            '        0\n'
            '        ,\n'
            '      \n'
            '    \n'
            '    {\\displaystyle \\operatorname {div} \\mathbf {h} =0,'
            '\\quad \\operatorname {rot} \\mathbf {h} ='
            '{\\frac {1}{c}}{\\frac {\\partial \\mathbf {e} }{\\partial t}}+'
            '{\\frac {4\\pi }{c}}\\rho \\mathbf {v} ,}\n'
            '  \n'
            '\n'
            'где e — микроскопическая напряжённость электрического поля, '
            'а произведение плотности электрических зарядов на их скорость \n'
            '  \n'
            '    \n'
            '      \n'
            '        ρ\n'
            '        \n'
            '          v\n'
            '        \n'
            '      \n'
            '    \n'
            '    {\\displaystyle \\rho \\mathbf {v} }\n'
            '  \n'
            ' соответствует плотности тока. '
            'При этом среднюю напряжённость называют магнитной индукцией:\n'
            '\n'
            '  \n'
            '    \n'
            '      \n'
            '        B\n'
            '        .\n'
            '      \n'
            '    \n'
            '    {\\displaystyle {\\overline {\\mathbf {h} }}=\\mathbf {B} .}\n'
            '  \n'
            '\n'
            '\n'
            '==== Токи намагничивания ====\n'
            '\n'
            'Усреднённые по объёму молекулярные токи называют токами намагничивания.\n'
        )
        cleaned = clean_wiki_extract(dirty)
        self.assertNotIn('displaystyle', cleaned)
        self.assertNotIn('\\mathbf', cleaned)
        self.assertNotIn('\u2061', cleaned)
        self.assertNotIn('\\', cleaned)
        # The duplicate glyph dump is removed; TeX is retained as raw formula text.
        self.assertIn('div h = 0', cleaned)
        self.assertIn('rot h = 1/c', cleaned)
        self.assertIn('(∂ e)/(∂ t)', cleaned)
        self.assertIn('h¯ = B', cleaned)
        self.assertIn('системой из двух уравнений (СГС):', cleaned)
        self.assertIn('где e — микроскопическая напряжённость', cleaned)
        self.assertIn('скорость ρ v соответствует плотности тока', cleaned)
        self.assertIn('магнитной индукцией:', cleaned)
        self.assertIn('==== Токи намагничивания ====', cleaned)
        self.assertIn('токами намагничивания', cleaned)
        # Still works through the full trim pipeline (headings → markers).
        trimmed, truncated = _trim_extract(dirty)
        self.assertFalse(truncated)
        self.assertNotIn('displaystyle', trimmed)
        self.assertIn('rot h = 1/c', trimmed)
        self.assertIn('ρ v соответствует плотности тока', trimmed)

    def test_math_cleanup_keeps_short_ascii_prose_before_formula(self):
        from games.puzzles.censorly.article.wiki import _strip_indented_math_lines

        text = (
            'NASA studies planetary systems.\n'
            'A simple relation is x = y.\n'
            '{\\displaystyle x = y}\n'
        )

        cleaned = _strip_indented_math_lines(text)

        self.assertIn('NASA studies planetary systems.', cleaned)
        self.assertIn('A simple relation is x = y.', cleaned)

    def test_latex_fraction_integral_and_relation_are_readable_tokens(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            r'{\displaystyle P={\frac {24\times 10^{15}\times 3600}'
            r'{24\times 365\times 3600}}=2,7\times 10^{12}}; '
            r'{\displaystyle \int \limits _{a}^{b}f(x)dx}; '
            r'{\displaystyle H(p,q)\leq E}'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('P = (24 × 10¹⁵ × 3600)/(24 × 365 × 3600) = 2,7 × 10¹²', cleaned)
        self.assertIn('∫ₐᵇ f(x)dx', cleaned)
        self.assertIn('H(p,q) ≤ E', cleaned)
        self.assertNotIn('\\frac', cleaned)
        self.assertNotIn('\\int', cleaned)

        tokens = tokenize_text(cleaned)
        service = {tok['surface']: tok['kind'] for tok in tokens if tok['surface'] in ('∫', '≤')}
        self.assertEqual(service, {'∫': 'stop', '≤': 'stop'})
        self.assertTrue(any(tok['surface'] == 'P' and tok['kind'] == 'content' for tok in tokens))

    def test_cfrac_supports_optional_alignment_argument(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            r'{\displaystyle \cfrac{1}{2}; '
            r'\cfrac[l]{a+b}{c}; \cfrac[r]{x}{y+z}}'
        )

        self.assertEqual(
            clean_wiki_extract(raw),
            '1/2; (a + b)/c; x/(y + z)',
        )

    def test_equation_tags_labels_and_number_suppression_are_removed(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            r'{\displaystyle x=1\tag{1}\label{eq:x}}; '
            r'{\displaystyle y=2\tag*{A}\nonumber}; '
            r'{\displaystyle z=3\notag}'
        )

        self.assertEqual(clean_wiki_extract(raw), 'x = 1; y = 2; z = 3')

    def test_operatorname_separates_function_name_from_its_argument(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        raw = (
            r'{\displaystyle \operatorname{rank}A + '
            r'\operatorname*{argmax}_{x} f(x)}'
        )
        expected = 'rank A + argmaxₓ f(x)'
        cleaned = clean_wiki_extract(raw, mark_formulas=True)

        self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
        tokens = tokenize_text(cleaned)
        self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_aligned_array_and_cases_drop_trailing_row_separators(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        formulas = (
            (
                r'{\displaystyle \begin{aligned}a&=b\\c&=d\\\end{aligned}}',
                'a = b; c = d',
            ),
            (
                r'{\displaystyle \begin{array}{cc}a&b\\c&d\\\end{array}}',
                'a b; c d',
            ),
            (
                r'{\displaystyle \begin{cases}0&x<0\\1&x\geq0\\\end{cases}}',
                '{0 x < 0; 1 x ≥ 0',
            ),
        )
        for raw, expected in formulas:
            with self.subTest(expected=expected):
                self.assertEqual(clean_wiki_extract(raw), expected)

    def test_negated_and_proportional_relations_render_as_symbols(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import FORMULA_END, FORMULA_START, tokenize_text

        formulas = (
            (r'{\displaystyle A\not\subseteq B}', 'A ⊈ B'),
            (r'{\displaystyle A\nsubseteq B}', 'A ⊈ B'),
            (r'{\displaystyle x\not\in A}', 'x ∉ A'),
            (r'{\displaystyle x\propto y}', 'x ∝ y'),
        )
        for raw, expected in formulas:
            with self.subTest(expected=expected, raw=raw):
                cleaned = clean_wiki_extract(raw, mark_formulas=True)
                self.assertEqual(cleaned, f'{FORMULA_START}{expected}{FORMULA_END}')
                tokens = tokenize_text(cleaned)
                self.assertEqual(''.join(token.get('display') or token['surface'] for token in tokens), expected)

    def test_latex_primitive_fractions_spacing_and_hat_are_readable(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            r'{\displaystyle {1 \over r^{2}} + {a+b \over c}; '
            r'\Phi_{E,S}~\equiv~\oint_{ S}E; \hat{H}}'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('1/r² + (a + b)/c', cleaned)
        self.assertIn('Φ₍E,S₎ ≡ ∮₍S₎ E', cleaned)
        self.assertIn('Ĥ', cleaned)
        self.assertNotIn('~', cleaned)

        token = next(token for token in tokenize_text(cleaned) if token['surface'] == '≡')
        self.assertEqual(token['kind'], 'stop')

        laplace = clean_wiki_extract(_load_censorly_testdata('pool/laplace.txt'))
        self.assertNotIn(' / ', laplace)
        self.assertIn('(∂²u)/(∂ x²)', laplace)
        gauss = clean_wiki_extract(_load_censorly_testdata('pool/gauss.txt'))
        self.assertNotIn('₍ ', gauss)
        self.assertNotIn('~', gauss)
        self.assertIn('∫₍V₎ 4π ρ dV', gauss)
        self.assertIn('∫₍V₎ ∇ · E', gauss)

    def test_pool_formula_fixtures_keep_equations_instead_of_vertical_glyph_dumps(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        orbital = _load_censorly_testdata('pool/orbital.txt')
        orbital_clean = clean_wiki_extract(orbital)
        self.assertIn('E = −(1/2)', orbital_clean)
        self.assertIn('mₑe⁴', orbital_clean)
        self.assertIn('n²ℏ²', orbital_clean)

        schrodinger = _load_censorly_testdata('pool/schrodinger.txt')
        schrodinger_clean = clean_wiki_extract(schrodinger)
        self.assertIn('∑', schrodinger_clean)
        self.assertIn('∂', schrodinger_clean)
        self.assertIn('√', schrodinger_clean)
        self.assertNotIn('\\displaystyle', schrodinger_clean)

    def test_latex_brackets_arrows_and_relations_render_as_open_math_tokens(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            r'{\displaystyle \langle x\rangle '
            r'\Longleftrightarrow \Rightarrow \longrightarrow '
            r'\subseteq \perp \otimes}'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('⟨x⟩ ⟺ ⇒ ⟶ ⊆ ⊥ ⊗', cleaned)

        token_kinds = {
            token['surface']: token['kind']
            for token in tokenize_text(cleaned)
            if token['surface'] in {'⟨', '⟩', '⟺', '⇒', '⟶', '⊆', '⊥', '⊗'}
        }
        self.assertEqual(
            token_kinds,
            {'⟨': 'stop', '⟩': 'stop', '⟺': 'stop', '⇒': 'stop', '⟶': 'stop',
             '⊆': 'stop', '⊥': 'stop', '⊗': 'stop'},
        )

        stat_mech = clean_wiki_extract(_load_censorly_testdata('pool/stat_mech.txt'))
        self.assertIn('⟨f⟩', stat_mech)
        self.assertNotIn('langle', stat_mech)
        self.assertNotIn('rangle', stat_mech)
        self.assertIn('∫₍H(p,q) ≤ E₎ dp dq', stat_mech)

        pythagoras = clean_wiki_extract(_load_censorly_testdata('pool/pythagoras.txt'))
        self.assertIn('⟺ a² + b² = c²', pythagoras)
        self.assertNotIn('Longleftrightarrow', pythagoras)

    def test_latex_accents_and_unavailable_subscripts_stay_compact_and_tokenizable(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            r'{\displaystyle \Phi_{E,S} + \dot{q_i} + \overline{N} + \ddot{x}'
            r' + \vec{r} + \vec{\lambda} + \vec{AB} + \overline{E=mc^{2}}}'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('Φ₍E,S₎ + qᵢ˙ + N¯ + x¨ + r⃗ + λ⃗ + vec(AB)', cleaned)
        self.assertIn('‾(E = mc²)', cleaned)

        service = {token['surface']: token['kind'] for token in tokenize_text(cleaned)}
        for symbol in ('₍', '₎', '˙', '¯', '¨'):
            self.assertEqual(service[symbol], 'stop')
        # An index letter is a hidden word of its own, guessed as «i».
        self.assertEqual(service['q'], 'content')
        index = next(token for token in tokenize_text(cleaned) if token.get('display') == 'ᵢ')
        self.assertEqual((index['surface'], index['kind'], index['script']), ('i', 'content', 'sub'))
        self.assertEqual(service['r⃗'], 'content')
        vector_token = next(token for token in tokenize_text(cleaned) if token['surface'] == 'r⃗')
        self.assertEqual(vector_token['length'], 1)

        stat_mech = clean_wiki_extract(_load_censorly_testdata('pool/stat_mech.txt'))
        self.assertIn('qᵢ˙', stat_mech)
        entropy = clean_wiki_extract(_load_censorly_testdata('pool/entropy.txt'))
        self.assertIn('N¯', entropy)
        quantum = clean_wiki_extract(_load_censorly_testdata('pool/quantum.txt'))
        self.assertIn('λ⃗', quantum)
        self.assertIn('X̂', quantum)
        self.assertIn('P̂', quantum)
        self.assertNotIn('hat(X)', quantum)
        self.assertNotIn('hat(P)', quantum)
        self.assertIn('∫₍−∞₎^(+∞) C(k)', quantum)
        schrodinger = clean_wiki_extract(_load_censorly_testdata('pool/schrodinger.txt'))
        self.assertIn('r⃗', schrodinger)

    def test_latex_function_names_are_separated_from_variables_and_arguments(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = r'{\displaystyle p_i\log p_i + \sin x + \cos{\frac{a}{R}}}'
        cleaned = clean_wiki_extract(raw)
        self.assertIn('pᵢ log pᵢ + sin x + cos (a/R)', cleaned)
        self.assertNotIn('cos ·', cleaned)

        words = [
            token['surface'] for token in tokenize_text(cleaned)
            if token['kind'] == 'content'
        ]
        self.assertIn('p', words)
        self.assertIn('i', words)
        self.assertIn('log', words)
        self.assertIn('sin', words)

        entropy = clean_wiki_extract(_load_censorly_testdata('pool/entropy.txt'))
        self.assertIn('pᵢ log pᵢ', entropy)
        pythagoras = clean_wiki_extract(_load_censorly_testdata('pool/pythagoras.txt'))
        self.assertIn('cos (c/R) = cos (a/R) · cos (b/R)', pythagoras)

    def test_latex_chemistry_and_text_wrappers_render_without_command_leaks(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        raw = (
            r'{\displaystyle {\ce {H2O\ -\ e^{-}->H^{+}{}+{\dot {O}}H}}}; '
            r'{\displaystyle {\ce {4{\dot {O}}H->O2{}+2H2O}}}; '
            r'{\displaystyle {\begin{cases}0&{\mbox{при}}\ H<E,\\'
            r'C&{\mbox{при}}\ H\leq E.\end{cases}}}'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('H₂O − e⁻ → H⁺ + O˙H', cleaned)
        self.assertIn('4O˙H → O₂ + 2H₂O', cleaned)
        self.assertIn('0 при H < E; C при H ≤ E.', cleaned)
        self.assertNotIn('\\ce', cleaned)
        self.assertNotIn('mbox', cleaned)
        self.assertNotIn('.;', cleaned)

        arrow_tokens = [
            token for token in tokenize_text(cleaned)
            if token['surface'] == '→'
        ]
        self.assertEqual(len(arrow_tokens), 2)
        self.assertTrue(all(token['kind'] == 'stop' for token in arrow_tokens))

        photosynthesis = clean_wiki_extract(_load_censorly_testdata('pool/photosynthesis.txt'))
        self.assertIn('H₂O − e⁻ → H⁺ + O˙H', photosynthesis)
        self.assertNotIn('ce H2O', photosynthesis)

    def test_strip_numeric_footnotes_keeps_miller_indices(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            'Минимум энергии достигается в направлениях рёбер куба '
            '[100], [010] и [001][1][12], то есть существует три оси.[99]\n'
            'Вода обладает потенциалом поверхности[уточнить]. '
            'Некоторые учёные[кто?] считают иначе.'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertIn('[100]', cleaned)
        self.assertIn('[010]', cleaned)
        self.assertIn('[001]', cleaned)
        self.assertNotIn('[1]', cleaned)
        self.assertNotIn('[12]', cleaned)
        self.assertNotIn('[99]', cleaned)
        self.assertNotIn('[уточнить]', cleaned)
        self.assertNotIn('[кто?]', cleaned)
        self.assertIn('куба [100], [010] и [001], то есть', cleaned)
        self.assertIn('поверхности.', cleaned)
        self.assertIn('учёные считают', cleaned)

    def test_fixtures_magnetism_math_dump(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = _load_censorly_testdata('magnetism_math_raw.txt')
        self.assertIn('displaystyle', raw)
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('displaystyle', cleaned)
        self.assertNotIn('\\mathbf', cleaned)
        self.assertIn('rot h =', cleaned)
        self.assertIn('уравнениями Лоренца', cleaned)
        self.assertIn('ρ v соответствует плотности тока', cleaned)

    def test_mathml_dump_without_canonical_tex_does_not_leave_vertical_garbage(self):
        from games.puzzles.censorly.article.wiki import _tex_group, clean_wiki_extract

        raw = _load_censorly_testdata('magnetism_math_raw.txt')
        marker = r'{\displaystyle'
        start = raw.find(marker)
        self.assertGreaterEqual(start, 0)
        group = _tex_group(raw, start)
        self.assertIsNotNone(group)
        mathml_only = raw[:start] + raw[group[1]:]
        cleaned = clean_wiki_extract(mathml_only)

        self.assertIn('описывается системой из двух уравнений (СГС):', cleaned)
        self.assertIn('где e — микроскопическая напряжённость', cleaned)
        self.assertNotIn('rot', cleaned)
        self.assertNotIn('displaystyle', cleaned)
        self.assertNotIn('\n        div\n', cleaned)

    def test_fixtures_magnetism_keeps_miller_directions(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = _load_censorly_testdata('magnetism_miller_raw.txt')
        self.assertIn('[100]', raw)
        cleaned = clean_wiki_extract(raw)
        self.assertIn('[100]', cleaned)
        self.assertIn('[010]', cleaned)
        self.assertIn('[001]', cleaned)
        self.assertNotIn('displaystyle', cleaned)
        self.assertIn('рёбер куба', cleaned)

    def test_fixtures_water_editorial_and_footnote(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = _load_censorly_testdata('water_editorial_raw.txt')
        self.assertIn('[уточнить]', raw)
        self.assertIn('[12]', raw)
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('[уточнить]', cleaned)
        self.assertNotIn('[12]', cleaned)
        self.assertIn('потенциалом поверхности.', cleaned)
        self.assertIn('поверхностное натяжение', cleaned)

    def test_fixtures_moscow_strips_mfa_pronunciation(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = _load_censorly_testdata('moscow_lead_raw.txt')
        self.assertIn('МФА:', raw)
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('МФА:', cleaned)
        self.assertNotIn('mɐ', cleaned)
        self.assertIn('Москва', cleaned)
        self.assertIn('столица России', cleaned)
        self.assertNotIn('()', cleaned)

    def test_strip_empty_mfa_label_keeps_foreign_name(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = 'Париж (фр. Paris МФА: ) — столица и крупнейший город Франции.'
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('МФА', cleaned)
        self.assertIn('Paris', cleaned)
        self.assertIn('(фр. Paris)', cleaned)
        self.assertIn('столица', cleaned)
        self.assertNotIn('()', cleaned)

    def test_strip_language_pronunciation_keeps_name_and_dates(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = (
            'Уильям Шекспир (англ. William Shakespeare, '
            'английское произношение: [ˌwɪljəm ˈʃeɪkspɪə(r)]; '
            '26 апреля 1564 года — 23 апреля 1616) — английский поэт.'
        )
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('произношение', cleaned)
        self.assertNotIn('ʃeɪkspɪə', cleaned)
        self.assertNotIn('ˈ', cleaned)
        self.assertIn('William Shakespeare', cleaned)
        self.assertIn('26 апреля 1564', cleaned)
        self.assertIn('английский поэт', cleaned)

    def test_strip_unlabeled_ipa_bracket_keeps_miller(self):
        from games.puzzles.censorly.article.wiki import clean_wiki_extract

        raw = 'Слово [mɐˈskva] рядом с направлением [100] и сноской[1].'
        cleaned = clean_wiki_extract(raw)
        self.assertNotIn('mɐ', cleaned)
        self.assertNotIn('[mɐ', cleaned)
        self.assertIn('[100]', cleaned)
        self.assertNotIn('[1]', cleaned)
        self.assertIn('Слово', cleaned)
        self.assertIn('рядом', cleaned)

    def test_public_payload_hides_wiki_pageid_until_won(self):
        from games.puzzles.censorly.play import public_payload
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload
        payload = build_puzzle_payload(
            wiki_title='Кот',
            body_text='Кот и собака живут вместе в доме.',
            wiki_pageid=12345,
            truncated=True,
        )
        before = public_payload({'revealed_lemmas': [], 'guesses': [], 'won': False}, payload)
        body_words = [
            token for token in payload['body_tokens']
            if token.get('kind') == 'content'
            or (token.get('kind') == 'stop' and token.get('length', 0) > 0)
        ]
        body_views = {token['id']: token for token in before['body_tokens']}
        self.assertEqual(before['total_words_count'], len(body_words))
        self.assertEqual(
            before['opened_words_count'],
            sum(bool(body_views[token['id']].get('revealed')) for token in body_words),
        )
        self.assertGreater(before['opened_words_count'], 0)  # «и» is open from the start.
        self.assertTrue(before['truncated'])
        self.assertIsNone(before.get('wiki_pageid'))
        self.assertIsNone(before.get('wiki_title'))
        self.assertEqual(before.get('wiki_fetched_label'), '')
        payload['fetched_at'] = '2026-10-05T01:30:00+00:00'
        dated = public_payload({'revealed_lemmas': [], 'guesses': [], 'won': False}, payload)
        self.assertEqual(
            dated.get('wiki_fetched_label'),
            'Версия статьи в Википедии на момент 5 октября 2026 года',
        )
        after = public_payload(
            {'revealed_lemmas': list(title_content_lemmas(payload)), 'guesses': [], 'won': True},
            payload,
        )
        self.assertEqual(after.get('wiki_pageid'), 12345)
        self.assertEqual(after.get('wiki_title'), 'Кот')

        with_guess = public_payload(
            {'revealed_lemmas': ['кот'], 'guesses': [], 'won': False}, payload,
        )
        guessed_views = {token['id']: token for token in with_guess['body_tokens']}
        self.assertEqual(
            with_guess['opened_words_count'],
            sum(bool(guessed_views[token['id']].get('revealed')) for token in body_words),
        )
        self.assertGreaterEqual(with_guess['opened_words_count'], before['opened_words_count'])

    def test_revealed_title_lemmas_are_treated_as_won_for_legacy_state(self):
        from games.puzzles.censorly.play import public_payload
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Кот', body_text='Кот и собака.', wiki_pageid=12345,
        )
        state = {
            'revealed_lemmas': list(title_content_lemmas(payload)),
            'guesses': [],
            'won': False,
        }
        view = public_payload(state, payload)
        self.assertTrue(view['won'])
        self.assertEqual(view['wiki_pageid'], 12345)


class CensorlyLatinGuessTests(TestCase):
    def test_latin_title_word_is_guessable(self):
        game, task, _h, _p = _make_puzzle_task(
            title='USB',
            body='USB — стандарт передачи данных. Кабель USB удобен.',
        )
        user = User.objects.create_user('cz_latin', password='x')
        result = apply_guess(game=game, task=task, word='usb', user=user)
        self.assertEqual(result['status'], 'won')

    def test_already_open_lemma_does_not_recount_hits(self):
        game, task, _h, _p = _make_puzzle_task(
            title='Чёрный кот',
            body='Кот и коты сидят. Чёрный цвет популярен.',
        )
        user = User.objects.create_user('cz_open', password='x')
        a = apply_guess(game=game, task=task, word='кот', user=user)
        self.assertEqual(a['status'], 'hit')
        self.assertGreater(a['hits'], 0)
        attempts_after_hit = a['attempts']
        b = apply_guess(game=game, task=task, word='коты', user=user)
        self.assertEqual(b['status'], 'already_open')
        self.assertEqual(b['guess_word'], 'коты')
        self.assertEqual(b['active_guess_index'], 0)
        self.assertTrue(b['active_token_ids'])
        self.assertEqual(b['hits'], 0)
        self.assertFalse(b['won'])
        self.assertEqual(b['attempts'], attempts_after_hit)
        c = apply_guess(game=game, task=task, word='кот', user=user)
        self.assertEqual(c['status'], 'duplicate')
        self.assertEqual(c['active_guess_index'], 0)
        self.assertEqual(c['guess_word'], 'кот')

    def test_already_open_from_hint_returns_token_ids(self):
        game, task, _h, puzzle = _make_puzzle_task(
            title='Заголовок',
            body='Слово спрятано в тексте. Слово повторяется.',
        )
        user = User.objects.create_user('cz_hint_open', password='x')
        token = next(
            tok for tok in puzzle['body_tokens']
            if tok.get('kind') == 'content' and tok.get('lemma') == lemma_of('слово')
        )
        first = apply_hint(game=game, task=task, token_id=token['id'], user=user)
        self.assertEqual(first['status'], 'hint')
        repeated = apply_hint(game=game, task=task, token_id=token['id'], user=user)
        self.assertEqual(repeated['status'], 'already_open')
        self.assertEqual(len(repeated['active_token_ids']), 2)


class CensorlySupportViewTests(TestCase):
    def setUp(self):
        Project.objects.get_or_create(id='sections')
        CheckerType.objects.get_or_create(id='censorly')
        project = Project.objects.get(id='sections')
        Game.objects.update_or_create(
            id=CENSORLY_GAME_ID,
            defaults={
                'name': 'Цензурки',
                'outside_name': 'Цензурки',
                'theme': 'test',
                'project': project,
                'author': 'test',
                'is_ready': False,
                'is_playable': True,
                'is_tournament': False,
                'rules': None,
                'tournament_rules': None,
                'general_rules': None,
                'section_default_rules': None,
            },
        )
        self.staff = User.objects.create_superuser('cz_sup', 'a@b.c', 'x')
        self.client = Client()
        self.client.force_login(self.staff)

    def test_generate_random_does_not_shadow_service(self):
        """Regression: view must call service, not recurse into itself."""
        from unittest.mock import patch

        from games.console.games.censorly import CensorlyRandomRow

        fake = CensorlyRandomRow(
            id=1,
            wiki_title='Тест',
            share_hash='abcd1234abcd1234',
            play_url='/censorly/r/abcd1234abcd1234/',
            created_at='2026-01-01 00:00',
            task_id=1,
            token_count=10,
            payload_bytes=100,
        )
        with patch(
            'games.console.http.views.censorly_create_random',
            return_value=fake,
        ) as mocked:
            resp = self.client.post(
                '/support/censorly/generate/',
                data=b'{}',
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertEqual(resp.json()['row']['wiki_title'], 'Тест')
        mocked.assert_called_once_with()

    def test_json_endpoints_reject_non_object_payloads(self):
        endpoints = (
            '/support/censorly/reorder/',
            '/support/censorly/from-title/',
            '/support/censorly/reset-progress/',
            '/support/censorly/refetch-text/',
            '/support/censorly/publish-start/',
            '/support/censorly/schedule/create/',
            '/support/censorly/schedule/generate/',
            '/support/censorly/offers/1/reject/',
        )
        for url in endpoints:
            with self.subTest(url=url):
                response = self.client.post(
                    url,
                    data=b'[]',
                    content_type='application/json',
                )

                self.assertEqual(response.status_code, 400)

    def test_numeric_party_identifiers_are_handled_as_bad_requests(self):
        response = self.client.post(
            '/support/censorly/reset-progress/',
            data=json.dumps({'number': 123}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            '/support/censorly/refetch-text/',
            data=json.dumps({'share_hash': 123}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_defer_and_restore_schedule_slot(self):
        from games.console.games.censorly import defer_censorly, restore_censorly

        game, task, _hash, _puzzle = _make_puzzle_task(title='Слот')
        link = GameTaskGroup.objects.get(game=game, task_group=task.task_group)
        RandomCensorlyGame.objects.filter(task_group=task.task_group).delete()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        deferred_rows = defer_censorly(link.pk)
        link.refresh_from_db()
        self.assertTrue(link.is_deferred)
        self.assertEqual(link.deferred_number, '1')
        self.assertEqual(deferred_rows[0].number, 1)
        self.assertTrue(deferred_rows[0].is_deferred)

        restored_rows = restore_censorly(link.pk)
        link.refresh_from_db()
        self.assertFalse(link.is_deferred)
        self.assertEqual(link.number, '1')
        self.assertFalse(restored_rows[0].is_deferred)

    def test_defer_and_restore_endpoints_return_schedule_rows(self):
        game, task, _hash, _puzzle = _make_puzzle_task(title='HTTP слот')
        link = GameTaskGroup.objects.get(game=game, task_group=task.task_group)
        RandomCensorlyGame.objects.filter(task_group=task.task_group).delete()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])

        response = self.client.post(f'/support/censorly/{link.pk}/defer/', data={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertTrue(response.json()['rows'][0]['is_deferred'])

        response = self.client.post(f'/support/censorly/{link.pk}/restore/', data={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertFalse(response.json()['rows'][0]['is_deferred'])

    def test_deferred_queue_has_independent_order_and_restore_appends(self):
        from games.console.games.censorly import defer_censorly, restore_censorly

        game = Game.objects.get(pk=CENSORLY_GAME_ID)
        links = []
        for index in range(3):
            _game, task, _hash, _puzzle = _make_puzzle_task(
                title=f'Очередь {index}',
            )
            link = GameTaskGroup.objects.get(game=game, task_group=task.task_group)
            RandomCensorlyGame.objects.filter(task_group=task.task_group).delete()
            link.number = str(index + 1)
            link.name = f'Цензурка #{index + 1}'
            link.save(update_fields=['number', 'name'])
            links.append(link)

        with patch(
            'games.console.games.censorly.is_censorly_number_published',
            return_value=False,
        ):
            defer_censorly(links[1].pk)
            defer_censorly(links[2].pk)

            links[1].refresh_from_db()
            links[2].refresh_from_db()
            self.assertEqual(links[1].deferred_number, '1')
            self.assertEqual(links[2].deferred_number, '2')

            restore_censorly(links[1].pk)

        links[1].refresh_from_db()
        links[2].refresh_from_db()
        self.assertFalse(links[1].is_deferred)
        self.assertEqual(links[1].number, '2')
        self.assertTrue(links[2].is_deferred)
        self.assertEqual(links[2].deferred_number, '1')

    def test_defer_rejects_already_deferred_slot(self):
        from games.console.games.censorly import (
            CensorlySupportError,
            defer_censorly,
        )

        game, task, _hash, _puzzle = _make_puzzle_task(title='Повторная очередь')
        link = GameTaskGroup.objects.get(game=game, task_group=task.task_group)
        RandomCensorlyGame.objects.filter(task_group=task.task_group).delete()
        link.number = '1'
        link.save(update_fields=['number'])

        with patch(
            'games.console.games.censorly.is_censorly_number_published',
            return_value=False,
        ):
            defer_censorly(link.pk)
            with self.assertRaises(CensorlySupportError):
                defer_censorly(link.pk)

    def test_refetch_replaces_article_text_and_keeps_attempts(self):
        from games.models import RandomCensorlyGame
        from games.puzzles.censorly.article.wiki import WikiArticle

        game, task, share_hash, puzzle = _make_puzzle_task(
            title='Кот',
            body='Старый текст про кота и дом, где живёт кот.',
        )
        tags = dict(task.tags)
        stored = dict(tags[CENSORLY_TAGS_KEY])
        stored['source_pool_title'] = 'Кот (пул)'
        tags[CENSORLY_TAGS_KEY] = stored
        task.tags = tags
        task.points = 7
        task.save(update_fields=['tags', 'points'])
        old_revision = task.attempt_revision
        Attempt.manager.create(
            task=task, game=game, anon_key='cz-refetch', text='дом',
            status='Ok', points=1,
        )
        ChainTaskState.objects.create(
            task=task, game=game, anon_key='cz-refetch',
            game_mode='general',
            state='{"guesses":["дом"],"won":false}',
        )
        page = self.client.get('/support/censorly/')
        self.assertContains(page, 'support_censorly.js')
        support_script = (Path(__file__).resolve().parents[2] / 'static' / 'js' / 'support_censorly.js').read_text(encoding='utf-8')
        self.assertIn('Скачать текст статьи заново', support_script)
        self.assertIn('data-cz-number', support_script)
        self.assertIn('data-cz-hash', support_script)

        fresh = 'Новый текст статьи: кот сидит у окна и смотрит на двор.'
        article = WikiArticle(
            title='Кот (другое имя)',
            pageid=99,
            extract=fresh,
            truncated=True,
            revid=123,
        )
        with patch('games.console.games.censorly.fetch_article', return_value=article):
            resp = self.client.post(
                '/support/censorly/refetch-text/',
                data=json.dumps({'share_hash': share_hash}),
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertEqual(resp.json()['wiki_title'], 'Кот')

        task.refresh_from_db()
        self.assertNotEqual(task.attempt_revision, old_revision)
        saved = task.tags[CENSORLY_TAGS_KEY]
        self.assertEqual(saved['body_text'], fresh)
        self.assertEqual(saved['wiki_title'], 'Кот')
        self.assertEqual(saved['wiki_pageid'], 99)
        self.assertEqual(saved['wiki_revid'], 123)
        self.assertTrue(saved['truncated'])
        self.assertEqual(saved['source_pool_title'], 'Кот (пул)')
        self.assertTrue(saved.get('fetched_at'))
        self.assertEqual(task.answer, 'Кот')
        self.assertEqual(task.points, 7)
        self.assertEqual(
            RandomCensorlyGame.objects.get(share_hash=share_hash).wiki_title,
            'Кот',
        )
        attempt = Attempt.manager.get(task=task, anon_key='cz-refetch')
        self.assertEqual(attempt.text, 'дом')
        state = ChainTaskState.objects.get(task=task, anon_key='cz-refetch')
        self.assertEqual(state.state, '{"guesses":["дом"],"won":false}')

    def test_refetch_command_reparses_saved_revision_and_skips_unchanged(self):
        from io import StringIO

        from django.core.management import call_command

        from games.puzzles.censorly.article.wiki import WikiArticle

        body = 'Старый текст про кота и дом, где живёт кот.'
        _game, same, _hash, _puzzle = _make_puzzle_task(title='Кот', body=body)
        _game2, fixed, _hash2, _puzzle2 = _make_puzzle_task(title='Пёс', body=body)
        for task in (same, fixed):
            tags = dict(task.tags)
            tags[CENSORLY_TAGS_KEY] = {**tags[CENSORLY_TAGS_KEY], 'wiki_revid': 555}
            task.tags = tags
            task.save(update_fields=['tags'])
        revisions = {task.pk: task.attempt_revision for task in (same, fixed)}
        fresh = 'Старый текст про кота и дом, где живёт кот. Формула a² + b² = c².'
        calls = []

        def fake_fetch(title, *, revid=None, session=None, html_cache_dir=None):
            calls.append((title, revid))
            return WikiArticle(
                title=title, pageid=1, revid=revid, extract=body if title == 'Кот' else fresh,
            )

        with patch('games.console.games.censorly.fetch_article', side_effect=fake_fetch), \
                patch('games.management.commands.refetch_censorly_texts.time.sleep'):
            out = StringIO()
            call_command('refetch_censorly_texts', '--dry-run', stdout=out, stderr=StringIO())
            self.assertIn('changed=1', out.getvalue())
            fixed.refresh_from_db()
            self.assertEqual(fixed.tags[CENSORLY_TAGS_KEY]['body_text'], body)

            call_command('refetch_censorly_texts', stdout=StringIO(), stderr=StringIO())

        self.assertTrue(all(revid == 555 for _title, revid in calls))
        same.refresh_from_db()
        fixed.refresh_from_db()
        self.assertEqual(same.attempt_revision, revisions[same.pk])
        self.assertNotEqual(fixed.attempt_revision, revisions[fixed.pk])
        self.assertEqual(fixed.tags[CENSORLY_TAGS_KEY]['body_text'], fresh)
        self.assertEqual(fixed.tags[CENSORLY_TAGS_KEY]['wiki_revid'], 555)

        calls.clear()
        with patch('games.console.games.censorly.fetch_article', side_effect=fake_fetch), \
                patch('games.management.commands.refetch_censorly_texts.time.sleep'):
            call_command(
                'refetch_censorly_texts', '--latest-revision', '--dry-run',
                stdout=StringIO(), stderr=StringIO(),
            )
        self.assertTrue(calls)
        self.assertTrue(all(revid is None for _title, revid in calls))


class CensorlyUxDailyTests(TestCase):
    def setUp(self):
        self.game, self.task, self.share_hash, self.puzzle = _make_puzzle_task(
            title='Кот',
            body='Кот сидит на окне. Собака лает. Птица летит.',
        )
        from datetime import timedelta

        from django.utils import timezone
        start = (timezone.now() + timedelta(days=30)).date()
        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = f'{start.isoformat()}T00:00:00+03:00'
        self.game.tags = tags
        self.game.is_ready = True
        self.game.save(update_fields=['tags', 'is_ready'])
        link = GameTaskGroup.objects.filter(
            game=self.game, task_group=self.task.task_group,
        ).first()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        self.staff = User.objects.create_user('cz_ux_staff', password='x', is_staff=True)
        self.plain = User.objects.create_user('cz_ux_plain', password='x', is_staff=False)
        self.client = Client()
        self.task.points = 20
        self.task.save(update_fields=['points'])
        self.task.task_group.points = 20
        self.task.task_group.save(update_fields=['points'])

    def _official_page_context(self):
        page = self.client.get('/censorly/1/')
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        timing_match = re.search(r'data-gameplay-context="([^"]+)"', html)
        gameplay_match = re.search(
            r'id="censorly-root"[^>]*data-context-token="([^"]+)"', html,
        )
        self.assertIsNotNone(timing_match)
        self.assertIsNotNone(gameplay_match)
        return unescape(timing_match.group(1)), unescape(gameplay_match.group(1))

    def _start_official_timer(self, context_token, session_id):
        return self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({
                'action': 'start',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 1,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=context_token,
        )

    def test_timer_client_report_is_logged_and_alerted_once(self):
        from unittest.mock import patch

        from django.core.cache import cache

        cache.clear()
        self.client.force_login(self.staff)
        report = {
            'action': 'client_report',
            'reason': 'start_failed',
            'details': {
                'online': False,
                'last_status': 403,
                'last_error': 'club_required',
                'session_id': str(uuid4()),
                'cookie': 'must not be kept',
            },
        }
        with patch(
            'games.ops.telegram.bot.alerts.publish_admin_alert',
            return_value=True,
        ) as publish, self.assertLogs('interoves.auth', level='INFO') as logs:
            # Accepted before any target/access checks: a refused target is
            # one of the failures the report exists to surface.
            first = self.client.post(
                '/censorly/999/timing/', data=json.dumps(report),
                content_type='application/json',
            )
            second = self.client.post(
                '/censorly/999/timing/', data=json.dumps(report),
                content_type='application/json',
            )

        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(publish.call_count, 1)
        kwargs = publish.call_args.kwargs
        self.assertEqual(kwargs['alert'], 'daily_timer_client_report')
        self.assertIn('Таймер не запустился после всех попыток', kwargs['payload']['text'])
        self.assertIn('club_required', kwargs['payload']['text'])
        logged = [line for line in logs.output if 'daily_timer_client_report' in line]
        self.assertEqual(len(logged), 2)
        self.assertIn('club_required', logged[0])
        self.assertNotIn('must not be kept', logged[0])
        self.assertFalse(DailySolveTiming.objects.filter(user=self.staff).exists())

    def test_timer_client_report_after_network_outage_is_logged_not_alerted(self):
        from unittest.mock import patch

        from django.core.cache import cache

        cache.clear()
        self.client.force_login(self.staff)

        def report(last_ok_age_s, site_ok_age_s=None):
            details = {
                'last_network': True,
                'last_error_name': 'TypeError',
                'last_ok_age_s': last_ok_age_s,
            }
            if site_ok_age_s is not None:
                details['site_ok_age_s'] = site_ok_age_s
            return json.dumps({
                'action': 'client_report',
                'reason': 'start_failed',
                'details': details,
            })

        with patch(
            'games.ops.telegram.bot.alerts.publish_admin_alert',
            return_value=True,
        ) as publish, self.assertLogs('interoves.auth', level='INFO') as logs:
            outage = self.client.post(
                '/censorly/999/timing/', data=report(210),
                content_type='application/json',
            )
            # The server answered recently: a timer problem, not an outage.
            recent = self.client.post(
                '/censorly/998/timing/', data=report(20),
                content_type='application/json',
            )
            # Offline according to the site probe too.
            offline = self.client.post(
                '/censorly/997/timing/', data=report(210, 200),
                content_type='application/json',
            )
            # The rest of the site answered: only the timer endpoint failed.
            endpoint = self.client.post(
                '/censorly/996/timing/', data=report(210, 5),
                content_type='application/json',
            )

        self.assertEqual(outage.status_code, 200, outage.content)
        self.assertEqual(recent.status_code, 200, recent.content)
        self.assertEqual(offline.status_code, 200, offline.content)
        self.assertEqual(endpoint.status_code, 200, endpoint.content)
        alerted = [call.kwargs['payload']['text'] for call in publish.call_args_list]
        self.assertEqual(len(alerted), 2)
        self.assertIn('/censorly/998/', alerted[0])
        self.assertIn('/censorly/996/', alerted[1])
        logged = [line for line in logs.output if 'daily_timer_client_report' in line]
        self.assertEqual(len(logged), 4)
        self.assertIn('"network_outage":true', logged[0])
        self.assertIn('"last_ok_age_s":210', logged[0])

    def test_timer_client_report_held_by_the_browser_is_an_outage(self):
        # iOS Safari, 2026-12-14 (/ladder/160/): the link held every request
        # for minutes. A probe got through in a short flush in between, so
        # the site looked reachable, but the report itself arrived 88 s
        # after it was built.
        import time
        from unittest.mock import patch

        from django.core.cache import cache

        cache.clear()
        self.client.force_login(self.staff)
        now_ms = int(time.time() * 1000)

        def report(held_ms):
            return json.dumps({
                'action': 'client_report',
                'reason': 'start_failed',
                'details': {
                    'last_network': True,
                    'last_error_name': 'TimeoutError',
                    'last_ok_age_s': 181,
                    'site_ok_age_s': 76,
                    'built_at_server_ms': now_ms - held_ms,
                },
            })

        with patch(
            'games.ops.telegram.bot.alerts.publish_admin_alert',
            return_value=True,
        ) as publish, self.assertLogs('interoves.auth', level='INFO') as logs:
            held = self.client.post(
                '/censorly/999/timing/', data=report(88_000),
                content_type='application/json',
            )
            # Sent on time while the site answered: the timer endpoint failed.
            prompt = self.client.post(
                '/censorly/998/timing/', data=report(1_000),
                content_type='application/json',
            )

        self.assertEqual(held.status_code, 200, held.content)
        self.assertEqual(prompt.status_code, 200, prompt.content)
        alerted = [call.kwargs['payload']['text'] for call in publish.call_args_list]
        self.assertEqual(len(alerted), 1)
        self.assertIn('/censorly/998/', alerted[0])
        self.assertNotIn('built_at_server_ms', alerted[0])
        logged = [line for line in logs.output if 'daily_timer_client_report' in line]
        self.assertEqual(len(logged), 2)
        self.assertIn('"network_outage":true', logged[0])
        self.assertRegex(logged[0], r'"held_s":(8[89]|9\d)\b')
        self.assertIn('"network_outage":false', logged[1])

    def test_timer_client_report_rejects_unknown_reason(self):
        response = self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({'action': 'client_report', 'reason': 'anything'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'bad_reason')

    def test_timing_rejects_non_uuid_session_id(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        timing_context_token, _gameplay_context_token = self._official_page_context()

        # The timing core keys leases by UUID; anything else used to return
        # 200 while silently never starting the clock.
        response = self._start_official_timer(timing_context_token, '1729000000000-123456789')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'bad_session_id')
        self.assertFalse(DailySolveTiming.objects.filter(
            game=self.game, task_group=self.task.task_group, user=self.staff,
        ).exists())

    def test_daily_play_page_renders_pause_overlay_around_censorly_board(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)

        response = self.client.get('/censorly/1/')

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-daily-pause-overlay', html)
        self.assertIn('data-daily-solve-board', html)
        self.assertIn('data-timing-url="/censorly/1/timing/"', html)
        self.assertLess(
            html.index('data-daily-pause-overlay'),
            html.index('data-daily-solve-board'),
        )
        self.assertLess(
            html.index('data-daily-solve-board'),
            html.index('id="censorly-root"'),
        )
        self.assertRegex(html, r'new-heading--page">\s*[^<]*№1\s*<')

    def test_guess_is_accepted_when_timer_failed_but_rejected_while_manually_paused(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        timing_context_token, gameplay_context_token = self._official_page_context()

        # The timer never started (network, browser quirk): not the player's
        # fault, so solving continues and the time just goes uncounted.
        without_timer = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({'word': 'собака', 'timing_session_id': str(uuid4())}),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
        )

        self.assertEqual(without_timer.status_code, 200, without_timer.json())
        self.assertIn(without_timer.json()['status'], ('hit', 'miss', 'won'))

        session_id = str(uuid4())
        started = self._start_official_timer(timing_context_token, session_id)
        self.assertEqual(started.status_code, 200)
        self.assertTrue(started.json()['is_authoritative'])

        auto_paused = self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({
                'action': 'auto_pause',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 2,
                'claimed_ms': 0,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=timing_context_token,
        )
        self.assertEqual(auto_paused.status_code, 200)

        after_auto_pause = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({
                'word': 'окно',
                'timing_session_id': session_id,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
        )
        self.assertEqual(after_auto_pause.status_code, 200, after_auto_pause.json())

        paused = self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({
                'action': 'pause',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 3,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=timing_context_token,
        )
        self.assertEqual(paused.status_code, 200)
        attempts_before = Attempt.manager.filter(task=self.task, user=self.staff).count()

        blocked_while_paused = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({
                'word': 'дом',
                'timing_session_id': session_id,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
        )
        self.assertEqual(blocked_while_paused.status_code, 409)
        self.assertEqual(blocked_while_paused.json()['error_code'], 'timer_not_running')
        self.assertTrue(blocked_while_paused.json()['daily_timing']['manually_paused'])
        self.assertEqual(
            Attempt.manager.filter(task=self.task, user=self.staff).count(),
            attempts_before,
        )

        resumed = self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({
                'action': 'resume',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 4,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=timing_context_token,
        )
        self.assertEqual(resumed.status_code, 200)

        accepted = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({
                'word': 'дом',
                'timing_session_id': session_id,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
        )

        self.assertEqual(accepted.status_code, 200)
        self.assertIn(accepted.json()['status'], ('hit', 'miss', 'won'))
        self.assertTrue(Attempt.manager.filter(task=self.task, user=self.staff).exists())

    def test_paused_timer_rejects_new_hints_but_answers_open_words(self):
        # Same order as guesses: moves that change nothing do not need the timer.
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        timing_context_token, gameplay_context_token = self._official_page_context()
        session_id = str(uuid4())
        started = self._start_official_timer(timing_context_token, session_id)
        self.assertEqual(started.status_code, 200)

        from games.puzzles.censorly.article.redact import title_opening_lemmas
        title_lemmas = title_opening_lemmas(self.puzzle)
        targets = []
        for token in self.puzzle['body_tokens']:
            if (
                token.get('kind') == 'content'
                and token.get('lemma') not in title_lemmas
                and token.get('initially_open') is not True
                and token.get('lemma') not in {t['lemma'] for t in targets}
            ):
                targets.append(token)
        opened, target = targets[:2]

        def hint(token):
            return self.client.post(
                '/censorly/1/hint/',
                data=json.dumps({'token_id': token['id'], 'timing_session_id': session_id}),
                content_type='application/json',
                HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
            )

        self.assertEqual(hint(opened).json()['status'], 'hint')

        paused = self.client.post(
            '/censorly/1/timing/',
            data=json.dumps({
                'action': 'pause',
                'session_id': session_id,
                'event_id': str(uuid4()),
                'seq': 2,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=timing_context_token,
        )
        self.assertEqual(paused.status_code, 200)
        again = hint(opened)
        self.assertEqual(again.status_code, 200, again.json())
        self.assertEqual(again.json()['status'], 'already_open')

        response = hint(target)
        self.assertEqual(response.status_code, 409, response.json())
        self.assertEqual(response.json()['error_code'], 'timer_not_running')
        state = json.loads(ChainTaskState.objects.get(task=self.task, user=self.staff).state)
        self.assertNotIn(target['lemma'], state['revealed_lemmas'])

    def test_stale_timer_lease_does_not_block_guesses(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        timing_context_token, gameplay_context_token = self._official_page_context()
        session_id = str(uuid4())
        started = self._start_official_timer(timing_context_token, session_id)
        self.assertEqual(started.status_code, 200)

        timing = DailySolveTiming.objects.get(
            game=self.game,
            task_group=self.task.task_group,
            user=self.staff,
        )
        session = timing.sessions.get(session_id=session_id)
        session.last_heartbeat_at = timezone.now() - timedelta(seconds=60)
        session.save(update_fields=['last_heartbeat_at'])

        response = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({
                'word': 'собака',
                'timing_session_id': session_id,
            }),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
        )

        self.assertEqual(response.status_code, 200, response.json())
        self.assertIn(response.json()['status'], ('hit', 'miss', 'won'))

    def test_guess_revives_a_stale_lease_and_share_shows_the_frozen_time(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        timing_context_token, gameplay_context_token = self._official_page_context()
        session_id = str(uuid4())
        self.assertEqual(self._start_official_timer(timing_context_token, session_id).status_code, 200)

        # Heartbeats lost for a minute while the player kept reading.
        timing = DailySolveTiming.objects.get(
            game=self.game, task_group=self.task.task_group, user=self.staff,
        )
        minute_ago = timezone.now() - timedelta(seconds=60)
        timing.team_interval_started_at = minute_ago
        timing.save(update_fields=['team_interval_started_at'])
        timing.sessions.filter(session_id=session_id).update(
            started_at=minute_ago, last_heartbeat_at=minute_ago,
        )

        def guess(word):
            return self.client.post(
                '/censorly/1/guess/',
                data=json.dumps({
                    'word': word,
                    'timing_session_id': session_id,
                    'timing_unconfirmed_ms': 50_000,
                }),
                content_type='application/json',
                HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=gameplay_context_token,
            )

        revived = guess('собака')
        self.assertEqual(revived.status_code, 200, revived.json())
        self.assertTrue(revived.json()['daily_timing']['is_authoritative'])
        timing.refresh_from_db()
        self.assertEqual(timing.client_credited_ms, 50_000)

        won = guess('кот').json()
        self.assertEqual(won['status'], 'won')
        timing.refresh_from_db()
        self.assertEqual(timing.client_credited_ms, 50_000)
        self.assertGreaterEqual(timing.frozen_ms, 50_000)
        self.assertIn('⏱️ {}'.format(format_elapsed(timing.frozen_ms // 1000)), won['share_text'])

    def test_random_hash_timing_context_uses_random_timing_route(self):
        self.client.force_login(self.staff)

        response = self.client.get(f'/censorly/r/{self.share_hash}/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'data-timing-url="/censorly/r/{self.share_hash}/timing/"',
        )
        self.assertContains(response, 'data-daily-pause-overlay')

    def test_orphan_random_hash_cannot_start_official_timer(self):
        self.client.force_login(self.staff)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()

        response = self.client.post(
            f'/censorly/r/{self.share_hash}/timing/',
            data=json.dumps({
                'action': 'start',
                'session_id': str(uuid4()),
                'event_id': str(uuid4()),
                'seq': 1,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(DailySolveTiming.objects.filter(
            game=self.game, task_group=self.task.task_group, user=self.staff,
        ).exists())

    def test_daily_share_hash_can_start_timer_without_random_game_marker(self):
        self.client.force_login(self.staff)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()

        response = self.client.post(
            f'/censorly/{self.share_hash}/timing/',
            data=json.dumps({
                'action': 'start',
                'session_id': str(uuid4()),
                'event_id': str(uuid4()),
                'seq': 1,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(DailySolveTiming.objects.filter(
            game=self.game, task_group=self.task.task_group, user=self.staff,
        ).exists())

    def test_replay_page_token_allows_guess_after_starting_over(self):
        from datetime import timedelta

        from django.utils import timezone

        tags = dict(self.game.tags or {})
        tags['censorly_publish_start'] = (
            f'{(timezone.localdate() - timedelta(days=1)).isoformat()}T00:00:00+03:00'
        )
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        self.client.force_login(self.staff)
        Profile.objects.create(user=self.staff, first_name='Staff', last_name='Tester')
        # Solved personally: a completion row alone may be the team's solve.
        ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.staff, game_mode='general',
            state=json.dumps({'guesses': [], 'won': True}),
        )
        PlayerCompletedGame.objects.create(
            user=self.staff,
            game=self.game,
            task_group=self.task.task_group,
            game_kind=CENSORLY_GAME_ID,
            game_instance_id=game_instance_id_for_task_group(self.game, self.task.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )

        page = self.client.get('/censorly/1/')
        self.assertEqual(page.status_code, 200)
        started = self.client.post('/censorly/1/replay/')
        self.assertEqual(started.status_code, 302)
        replay_page = self.client.get(started['Location'])
        self.assertEqual(replay_page.status_code, 200)
        match = re.search(r'data-context-token="([^"]+)"', replay_page.content.decode())
        self.assertIsNotNone(match)

        guess = self.client.post(
            '/censorly/1/guess/',
            data=json.dumps({'word': 'собака'}),
            content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=unescape(match.group(1)),
        )

        self.assertEqual(guess.status_code, 200)
        self.assertIn(guess.json()['status'], ('hit', 'miss', 'won'))
        self.assertFalse(guess.json().get('reload_required'))

    def test_active_replay_control_is_visible_without_official_completion(self):
        from django.template.loader import render_to_string

        html = render_to_string('site/partials/replay_controls.html', {
            'replay_active': True,
            'official_completed': False,
            'custom_reset_enabled': False,
            'replay_url': '/censorly/1/replay/',
            'replay_exit_url': '/censorly/1/replay/exit/',
        })
        controls = re.search(r'<div class="new-replay-controls[^>]*>', html)

        self.assertIsNotNone(controls)
        self.assertNotIn(' hidden', controls.group(0))
        self.assertIn('Вернуться к первому решению', html)

    def test_staff_opens_unpublished_number(self):
        self.client.force_login(self.staff)
        resp = self.client.get('/censorly/1/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'censorly-root')
        self.assertContains(resp, 'data-like-btn')
        self.assertContains(resp, 'data-dislike-btn')

    def test_like_dislike_endpoint_accepts_censorly_task(self):
        self.client.force_login(self.staff)
        resp = self.client.post(
            f'/like-dislike/{self.task.id}/',
            {'game_id': CENSORLY_GAME_ID, 'likes': 1, 'dislikes': 0},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['likes'], 1)
        self.assertTrue(resp.json()['liked'])

    def test_like_dislike_endpoint_rejects_malformed_reaction(self):
        self.client.force_login(self.staff)
        resp = self.client.post(
            f'/like-dislike/{self.task.id}/',
            {'game_id': CENSORLY_GAME_ID, 'likes': 'oops', 'dislikes': 0},
        )
        self.assertEqual(resp.status_code, 400)

    def test_random_game_post_redirects_non_subscriber(self):
        from unittest.mock import patch

        with patch('games.site.views.daily.censorly.has_club_access', return_value=False):
            response = self.client.post('/censorly/random/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/subscription/')

    def test_random_game_post_redirects_subscriber_to_random_game(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        random_game = SimpleNamespace(share_hash='abcd1234abcd1234')
        with patch('games.site.views.daily.censorly.has_club_access', return_value=True), \
             patch('games.puzzles.censorly.random_game.get_or_create_random_game', return_value=random_game):
            response = self.client.post('/censorly/random/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/censorly/r/abcd1234abcd1234/')

    def test_results_page_survives_random_hash_sibling(self):
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()
        checker = CheckerType.objects.get(pk='censorly')
        random_group = TaskGroup.objects.create(
            label='censorly:random:extra', checker=checker, points=1,
        )
        share_hash = 'dc41833082925e97'
        RandomCensorlyGame.objects.create(
            wiki_title='Случайная статья',
            share_hash=share_hash,
            task_group=random_group,
        )
        GameTaskGroup.objects.create(
            game=self.game,
            task_group=random_group,
            number=share_hash,
            name='Случайная цензурка',
            share_hash=share_hash,
        )
        numbers = [link.number for link in GameTaskGroup.sorted_links(game=self.game)]
        listed = [
            link.number for link in GameTaskGroup.sorted_links(
                list(GameTaskGroup.objects.filter(game=self.game)),
            )
        ]
        ordered = [
            link.number for link in GameTaskGroup.order_queryset_by_number(
                GameTaskGroup.objects.filter(game=self.game),
            )
        ]
        self.assertEqual(numbers, ['1'])
        self.assertEqual(listed, ['1'])
        self.assertEqual(ordered, ['1'])
        self.client.force_login(self.staff)
        resp = self.client.get('/censorly/1/results/')
        self.assertEqual(resp.status_code, 200)
        random_results = self.client.get(f'/censorly/{share_hash}/results/')
        self.assertEqual(random_results.status_code, 200)

    def test_results_page_renders_through_compat_sql_aggregate_module(self):
        from games.results.sql import get_sql_aggregated_game_actor_rows

        link = GameTaskGroup.objects.get(task_group=self.task.task_group)
        RandomCensorlyGame.objects.filter(task_group=self.task.task_group).delete()
        link.number = '1'
        link.name = 'Цензурка #1'
        link.save(update_fields=['number', 'name'])
        self.client.force_login(self.staff)
        with patch(
            'games.results.sql.get_sql_aggregated_game_actor_rows',
            wraps=get_sql_aggregated_game_actor_rows,
        ) as aggregate:
            response = self.client.get('/censorly/1/results/')
        self.assertEqual(response.status_code, 200)
        aggregate.assert_called()

    def test_plain_cannot_open_unpublished(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get('/censorly/1/').status_code, 404)

    def test_accent_length_ignores_combining_marks(self):
        from games.puzzles.censorly.text.tokenize import letter_length, tokenize_text
        self.assertEqual(letter_length('мо́ре'), 4)
        toks = tokenize_text('мо́ре')
        content = [t for t in toks if t['kind'] == 'content'][0]
        self.assertEqual(content['length'], 4)
        # Surfaces are stored without combining accents.
        self.assertNotIn('\u0301', content['surface'])
        self.assertEqual(content['surface'], 'море')

    def test_hyphen_splits_and_unusual_symbols_stay_visible(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        def kinds(text):
            return [
                (t['kind'], t['surface'])
                for t in tokenize_text(text)
                if t['kind'] != 'space'
            ]

        self.assertEqual(
            kinds('Санкт-Петербург и по-русски'),
            [
                ('content', 'Санкт'),
                ('punct', '-'),
                ('content', 'Петербург'),
                ('stop', 'и'),
                ('stop', 'по'),
                ('punct', '-'),
                ('content', 'русски'),
            ],
        )
        self.assertEqual(
            kinds('сло\u00adво и слово\u200bслово'),
            [
                ('content', 'слово'),
                ('stop', 'и'),
                ('content', 'словослово'),
            ],
        )
        self.assertEqual(
            kinds('поле α, H₂O, mc², 東京 и файл_имя'),
            [
                ('content', 'поле'),
                ('content', 'α'),
                ('punct', ','),
                ('content', 'H'),
                ('punct', '₂'),
                ('content', 'O'),
                ('punct', ','),
                ('content', 'mc'),
                ('punct', '²,'),
                ('content', '東京'),
                ('stop', 'и'),
                ('content', 'файл_имя'),
            ],
        )

    def test_title_lemmas_marked_without_colors(self):
        from games.puzzles.censorly.article.redact import build_public_view
        payload = build_puzzle_payload(
            wiki_title='Красная площадь Москва',
            body_text='Красная площадь в Москве.',
        )
        self.assertNotIn('title_color_map', payload)
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        title_masks = [t for t in view['title_tokens'] if t.get('kind') == 'content']
        self.assertTrue(title_masks)
        self.assertTrue(all(t.get('title_lemma') for t in title_masks))
        self.assertTrue(all('title_color' not in t for t in title_masks))

    def test_hint_forbidden_on_title_lemma(self):
        from games.puzzles.censorly.play import apply_hint
        from games.puzzles.censorly.text.tokenize import title_content_lemmas
        title_lemmas = title_content_lemmas(self.puzzle)
        title_tok = next(
            t for t in self.puzzle['title_tokens']
            if t.get('kind') == 'content' and t.get('lemma') in title_lemmas
        )
        result = apply_hint(
            game=self.game, task=self.task, token_id=title_tok['id'], user=self.staff,
        )
        self.assertEqual(result['status'], 'error')

        body_tok = next(
            t for t in self.puzzle['body_tokens']
            if t.get('kind') == 'content'
            and t.get('lemma')
            and t.get('lemma') not in title_lemmas
        )
        ok = apply_hint(
            game=self.game, task=self.task, token_id=body_tok['id'], user=self.staff,
        )
        self.assertEqual(ok['status'], 'hint')
        self.assertEqual(ok['hints_taken'], 1)
        self.assertEqual(ok['points'], 19)

    def test_lead_bracket_token_ids(self):
        from games.puzzles.censorly.article.redact import lead_bracket_token_ids
        payload = build_puzzle_payload(
            wiki_title='Пчела',
            body_text=(
                'Медоносная пчела (лат. Apis mellifera [пчела]) — вид пчёл (насекомых).\n'
                'Пчёлы (рабочие) собирают мёд.'
            ),
        )
        ids = lead_bracket_token_ids(payload)
        words = [t['surface'] for t in payload['body_tokens'] if t['id'] in ids]
        self.assertEqual(words, ['лат', 'Apis', 'mellifera', 'пчела', 'насекомых'])

    def test_hint_forbidden_in_lead_brackets(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.play import apply_hint
        puzzle = build_puzzle_payload(
            wiki_title='Альфа',
            body_text='Альфа (греческая буква) — первая буква. Бета (кошка) рядом.',
        )
        self.task.tags = {CENSORLY_TAGS_KEY: puzzle}
        self.task.answer = 'Альфа'
        self.task.save(update_fields=['tags', 'answer'])
        by_surface = {
            t['surface']: t for t in puzzle['body_tokens'] if t.get('kind') == 'content'
        }
        view = build_public_view(puzzle)
        public = {t['id']: t for t in view['body_tokens']}
        self.assertTrue(public[by_surface['греческая']['id']].get('no_hint'))
        self.assertNotIn('no_hint', public[by_surface['кошка']['id']])

        refused = apply_hint(
            game=self.game, task=self.task, token_id=by_surface['греческая']['id'],
            user=self.staff,
        )
        self.assertEqual(refused['status'], 'error')
        ok = apply_hint(
            game=self.game, task=self.task, token_id=by_surface['кошка']['id'],
            user=self.staff,
        )
        self.assertEqual(ok['status'], 'hint')

    def test_hint_forbidden_on_any_title_lemma_in_body(self):
        """Title words repeated in the body stay unhintable."""
        from games.puzzles.censorly.play import apply_hint, puzzle_from_task
        title = 'Альфа Бета Гамма Дельта Эпсилон Дзета'
        body = 'Альфа и дзета встречаются в тексте.'
        puzzle = build_puzzle_payload(wiki_title=title, body_text=body)
        self.task.tags = {CENSORLY_TAGS_KEY: puzzle}
        self.task.answer = title
        self.task.save(update_fields=['tags', 'answer'])
        from games.puzzles.censorly.text.tokenize import title_content_lemmas
        lemmas = title_content_lemmas(puzzle)
        self.assertGreaterEqual(len(lemmas), 6)
        tok = next(
            t for t in puzzle['body_tokens']
            if t.get('kind') == 'content' and t.get('lemma') in lemmas
        )
        result = apply_hint(
            game=self.game, task=self.task, token_id=tok['id'], user=self.staff,
        )
        self.assertEqual(result['status'], 'error')
        self.assertIsNotNone(puzzle_from_task(self.task))

    def test_mask_endings_and_heading_tokens(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.text.tokenize import HEADING_END, HEADING_START, build_puzzle_payload
        payload = build_puzzle_payload(
            wiki_title='Кот',
            body_text=(
                f'Красивого кота.\n{HEADING_START}История{HEADING_END}\n'
                'Дальше текст.'
            ),
        )
        heading_words = [
            t for t in payload['body_tokens']
            if t.get('in_heading') and t.get('kind') == 'content'
        ]
        self.assertEqual(len(heading_words), 1)
        self.assertEqual(heading_words[0]['surface'], 'История')
        self.assertTrue(any(t.get('kind') == 'heading_break' for t in payload['body_tokens']))
        content = next(
            t for t in payload['body_tokens']
            if t.get('kind') == 'content' and t.get('ending')
        )
        self.assertEqual(content['ending'], 'ого')
        view = build_public_view(payload, revealed_lemmas=set(), won=False, show_endings=True)
        masked = next(t for t in view['body_tokens'] if t.get('id') == content['id'])
        self.assertEqual(masked.get('ending'), content['ending'])
        self.assertFalse(masked.get('revealed'))
        heading_view = next(
            t for t in view['body_tokens']
            if t.get('in_heading') and t.get('kind') == 'content'
        )
        self.assertFalse(heading_view.get('revealed'))
        self.assertTrue(heading_view.get('in_heading'))

    def test_short_lemma_endings_are_shown(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.text.normalize import split_stem_ending
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload
        # Grammatical tails, not the leftover after the lemma.
        # кошек and бежал have a zero ending; кошками keeps the full -ами.
        self.assertEqual(split_stem_ending('города'), ('город', 'а'))
        self.assertEqual(split_stem_ending('кошек'), ('кошек', ''))
        self.assertEqual(split_stem_ending('бежал'), ('бежал', ''))
        self.assertEqual(split_stem_ending('красивого'), ('красив', 'ого'))
        self.assertEqual(split_stem_ending('кошками'), ('кошк', 'ами'))
        payload = build_puzzle_payload(wiki_title='Кот', body_text='Красивого вида.')
        view = build_public_view(payload, revealed_lemmas=set(), won=False, show_endings=True)
        masked = next(
            t for t in view['body_tokens']
            if t.get('kind') == 'content' and t.get('ending') == 'ого'
        )
        self.assertEqual(masked.get('ending'), 'ого')
        # Non-letter junk still must not appear as an ending hint.
        target = next(t for t in payload['body_tokens'] if t.get('id') == masked['id'])
        target['ending'] = 'а1'
        target['stem_length'] = 5
        view2 = build_public_view(payload, revealed_lemmas=set(), won=False, show_endings=True)
        masked2 = next(t for t in view2['body_tokens'] if t.get('id') == target['id'])
        self.assertNotIn('ending', masked2)

    def test_only_guessed_words_marked_after_win(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.text.normalize import lemma_of
        payload = build_puzzle_payload(
            wiki_title='Кот',
            body_text='Кот и собака рядом.',
        )
        guessed = {lemma_of('кот')}
        view = build_public_view(payload, revealed_lemmas=guessed, won=True)
        by_lemma = {
            t.get('lemma'): t
            for t in view['body_tokens']
            if t.get('kind') == 'content'
        }
        self.assertTrue(by_lemma[lemma_of('кот')]['guessed'])
        self.assertTrue(by_lemma[lemma_of('собака')]['revealed'])
        self.assertFalse(by_lemma[lemma_of('собака')].get('guessed'))

    def test_accented_guess_is_accepted(self):
        from games.puzzles.censorly.text.normalize import is_guessable_word, normalize_surface
        self.assertTrue(is_guessable_word('мо́ре'))
        self.assertTrue(is_guessable_word('θέρμη'))
        self.assertTrue(is_guessable_word('東京'))
        self.assertFalse(is_guessable_word('Санкт-Петербург'))
        self.assertFalse(is_guessable_word('mc²'))
        self.assertEqual(normalize_surface('мо́ре'), 'море')
        game, task, _h, _p = _make_puzzle_task(
            title='Море',
            body='Море шумит. В море плавают.',
        )
        # Rebuild with accented surface in body
        puzzle = build_puzzle_payload(
            wiki_title='Море',
            body_text='Мо́ре шумит у берега.',
        )
        task.tags = {CENSORLY_TAGS_KEY: puzzle}
        task.save(update_fields=['tags'])
        user = User.objects.create_user('cz_accent', password='x')
        result = apply_guess(game=game, task=task, word='мо́ре', user=user)
        self.assertIn(result['status'], ('hit', 'won'))

    def test_results_adapter_registered(self):
        from games.daily.projection.results import get_daily_results_adapter
        adapter = get_daily_results_adapter('censorly')
        self.assertIsNotNone(adapter)
        self.assertEqual(adapter.task_variant, 'alphabetty')

    def test_statistics_adapter_smoke(self):
        from games.daily.timing.statistics import DAILY_STATISTICS_ADAPTERS, _censorly
        self.assertIn('censorly', DAILY_STATISTICS_ADAPTERS)
        data = _censorly(self.task, self.game, {})
        self.assertEqual(data['kind'], 'censorly')
        self.assertEqual(data['solved'], 0)


class CensorlyPoolExtractTests(SimpleTestCase):
    """Frozen ruwiki extracts from the article pool. No live fetch."""

    def test_pool_extracts_stay_readable_after_clean(self):
        from games.puzzles.censorly.article.wiki import _trim_extract
        from games.puzzles.censorly.text.tokenize import tokenize_text

        pool = _CENSORLY_TESTDATA / 'pool'
        files = sorted(pool.glob('*.txt'))
        self.assertEqual(len(files), 15)
        for path in files:
            raw = path.read_text(encoding='utf-8')
            cleaned, _truncated = _trim_extract(raw)
            self.assertGreater(len(cleaned), 3500, path.name)
            self.assertNotIn('displaystyle', cleaned, path.name)
            self.assertNotIn('\\mathbf', cleaned, path.name)
            self.assertNotIn('МФА:', cleaned, path.name)
            content = [
                t for t in tokenize_text(cleaned)
                if t['kind'] == 'content'
            ]
            self.assertGreater(len(content), 200, path.name)

    def test_paris_lead_endings_are_inflectional(self):
        """Paris lead: столиц[а], крупнейш[ий], город[∅], франци[и]."""
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.article.wiki import _trim_extract
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        raw = (_CENSORLY_TESTDATA / 'pool' / 'paris.txt').read_text(encoding='utf-8')
        cleaned, _truncated = _trim_extract(raw)
        payload = build_puzzle_payload(wiki_title='Париж', body_text=cleaned)
        content = [
            t for t in payload['body_tokens']
            if t.get('kind') == 'content'
        ]

        def surface(tok):
            return normalize_surface(tok.get('surface') or '')

        idx = next(
            i for i, tok in enumerate(content)
            if surface(tok) == 'столица'
            and surface(content[i + 1]) == 'крупнейший'
            and surface(content[i + 2]) == 'город'
            and surface(content[i + 3]) == 'франции'
        )
        capital, largest, city, france = content[idx:idx + 4]
        self.assertEqual(capital.get('ending'), 'а')
        self.assertEqual(capital.get('stem_length'), len('столиц'))
        self.assertEqual(largest.get('ending'), 'ий')
        self.assertEqual(largest.get('stem_length'), len('крупнейш'))
        self.assertNotIn('ending', city)
        self.assertEqual(france.get('ending'), 'и')
        self.assertEqual(france.get('stem_length'), len('франци'))

        view = build_public_view(
            payload, revealed_lemmas=set(), won=False, show_endings=True,
        )
        by_id = {t['id']: t for t in view['body_tokens']}
        self.assertEqual(by_id[capital['id']].get('ending'), 'а')
        self.assertEqual(by_id[largest['id']].get('ending'), 'ий')
        self.assertNotIn('ending', by_id[city['id']])
        self.assertEqual(by_id[france['id']].get('ending'), 'и')
        self.assertEqual(by_id[france['id']].get('stem_length'), len('франци'))


class CensorlyHeadingLevelTests(SimpleTestCase):
    def test_formula_cleanup_preserves_heading_after_formula(self):
        from games.puzzles.censorly.article.wiki import _trim_extract
        from games.puzzles.censorly.text.tokenize import HEADING_START

        body, truncated = _trim_extract(
            'Формула {\\displaystyle x = 1}.\n\n'
            '=== Подзаголовок ===\n\n'
            'Текст после заголовка.'
        )

        self.assertFalse(truncated)
        self.assertIn(HEADING_START, body)
        self.assertNotIn('===', body)

    def test_old_saved_extract_repairs_heading_joined_to_following_text(self):
        from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION
        from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload

        resolved = resolve_puzzle_payload({
            'wiki_title': 'Статья',
            'body_text': 'Формула x = 1.\n\n=== Подзаголовок === Текст после заголовка.',
            'splitter_version': CENSORLY_SPLITTER_VERSION - 1,
        })

        heading_words = [
            token for token in resolved['body_tokens']
            if token.get('in_heading') and token.get('kind') == 'content'
        ]
        self.assertEqual([token['surface'] for token in heading_words], ['Подзаголовок'])
        self.assertNotIn('===', resolved['body_text'])

    def test_stacked_wiki_headings_keep_level(self):
        from games.puzzles.censorly.article.wiki import _headings_to_marked
        from games.puzzles.censorly.text.tokenize import HEADING_END, HEADING_START

        marked = _headings_to_marked(
            'Абзац.\n\n== Раздел ==\n=== Подраздел ===\n==== Подподраздел ====\nДальше.\n'
        )
        payload = build_puzzle_payload(wiki_title='Кот', body_text=marked)
        words = [
            t for t in payload['body_tokens']
            if t.get('in_heading') and t.get('kind') == 'content'
        ]
        self.assertEqual(
            [(t['surface'], t['heading_level']) for t in words],
            [('Раздел', 2), ('Подраздел', 3), ('Подподраздел', 4)],
        )
        view = build_public_view(payload, revealed_lemmas=set(), won=False)
        view_words = [
            t for t in view['body_tokens']
            if t.get('in_heading') and t.get('kind') == 'content'
        ]
        self.assertEqual([t['heading_level'] for t in view_words], [2, 3, 4])
        # Older markers without a level stay a section heading.
        legacy = build_puzzle_payload(
            wiki_title='Кот',
            body_text=f'Текст.\n{HEADING_START}История{HEADING_END}\nЕщё.',
        )
        legacy_word = next(
            t for t in legacy['body_tokens']
            if t.get('in_heading') and t.get('kind') == 'content'
        )
        self.assertEqual(legacy_word['heading_level'], 2)


class CensorlyShareExcerptTests(SimpleTestCase):
    def _visible(self, runs):
        return ''.join(run.get('text', '') for run in runs if run.get('kind') == 'text')

    def test_excerpt_masks_title_and_first_paragraph(self):
        from games.puzzles.censorly.article.redact import unsolved_share_runs

        payload = build_puzzle_payload(
            wiki_title='Пари\u0301ж',
            body_text=(
                'Столица и крупнейший город Франции.\n\n'
                'Следующий абзац про историю не должен попасть на карточку.'
            ),
        )
        title, lead = unsolved_share_runs(payload)
        blob = json.dumps({'title': title, 'lead': lead}, ensure_ascii=False)
        self.assertTrue(any(run.get('kind') == 'mask' and run.get('title') for run in title))
        self.assertNotIn('Париж', blob)
        self.assertNotIn('Столица', blob)
        self.assertNotIn('Следующий', blob)
        self.assertNotIn('историю', blob)
        self.assertIn(' и ', self._visible(lead))
        self.assertTrue(any(run.get('kind') == 'break' for run in lead))
        self.assertGreater(sum(1 for run in lead if run.get('kind') == 'mask'), 4)

    def test_excerpt_keeps_later_paragraphs_masked(self):
        from games.puzzles.censorly.article.redact import unsolved_share_runs
        from games.puzzles.censorly.text.tokenize import HEADING_END, HEADING_START

        payload = build_puzzle_payload(
            wiki_title='Кот',
            body_text=f'Начальный абзац.\n{HEADING_START}История{HEADING_END}\nДальше текст.',
        )
        title, lead = unsolved_share_runs(payload)
        blob = json.dumps({'title': title, 'lead': lead}, ensure_ascii=False)
        self.assertTrue(any(run.get('kind') == 'mask' for run in title))
        self.assertNotIn('Кот', blob)
        self.assertNotIn('История', blob)
        self.assertNotIn('Дальше', blob)
        self.assertNotIn('Начальный', blob)
        self.assertIn('.', self._visible(lead))
        self.assertGreaterEqual(sum(1 for run in lead if run.get('kind') == 'break'), 1)
        self.assertGreaterEqual(sum(1 for run in lead if run.get('kind') == 'mask'), 3)

    def test_solved_result_includes_share_card(self):
        from datetime import date
        from types import SimpleNamespace
        from unittest.mock import patch

        from games.puzzles.censorly.ids import CENSORLY_TAGS_KEY
        from games.puzzles.censorly.play import attach_solve_meta

        puzzle = build_puzzle_payload(
            wiki_title='Пари\u0301ж',
            body_text='Столица Франции.\n\nСледующий абзац.',
        )
        view = build_public_view(puzzle, won=True)
        view['won'] = True
        view['attempts'] = 4
        view['hints'] = 0
        task = SimpleNamespace(
            task_group_id=None,
            get_points=lambda: 20,
            tags={CENSORLY_TAGS_KEY: puzzle},
            checker_data='',
        )
        actor = {'user': object(), 'replay_slot': None}
        with patch('games.puzzles.censorly.play.elapsed_seconds_for_actor', return_value=90), \
             patch('games.daily.page.share.card.publish_date_for', return_value=date(2026, 10, 1)):
            attach_solve_meta(
                view,
                game=SimpleNamespace(project_id='sections'),
                task=task,
                number=3,
                actor=actor,
            )
        card = view['share_card']
        blob = json.dumps(card, ensure_ascii=False)
        self.assertEqual(card['kind'], 'censorly')
        self.assertTrue(card['article_title_runs'][0].get('title'))
        self.assertNotIn('Париж', blob)
        self.assertNotIn('Столица', blob)
        self.assertNotIn('Следующий', blob)
        self.assertEqual(card['headline'], 'Цензурка #3 решена за 1:30')
        self.assertEqual(card['brand'], 'interoves.com/censorly/3')

    def test_replay_omits_share_card(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from games.puzzles.censorly.play import attach_solve_meta

        puzzle = build_puzzle_payload(wiki_title='Кот', body_text='Кот сидит.')
        view = build_public_view(puzzle, won=True)
        view['won'] = True
        view['attempts'] = 1
        view['hints'] = 0
        task = SimpleNamespace(task_group_id=None, get_points=lambda: 20)
        with patch('games.puzzles.censorly.play.elapsed_seconds_for_actor', return_value=30):
            attach_solve_meta(
                view,
                game=SimpleNamespace(project_id='sections'),
                task=task,
                number=1,
                actor={'user': object(), 'replay_slot': 1},
            )
        self.assertNotIn('share_card', view)
        self.assertNotIn('share_text', view)


class CensorlyMinimalTitleAttemptsTests(SimpleTestCase):
    def _minimum(self, title, body='Текст статьи.'):
        from games.puzzles.censorly.play import minimal_title_attempts
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        return minimal_title_attempts(build_puzzle_payload(wiki_title=title, body_text=body))

    def test_one_guess_per_distinct_title_lemma(self):
        self.assertEqual(self._minimum('Война и мир'), 2)
        self.assertEqual(self._minimum('Санкт-Петербург'), 2)

    def test_repeated_title_lemma_opens_with_one_guess(self):
        self.assertEqual(self._minimum('Мир, мир, мир'), 1)

    def test_one_root_words_share_a_guess(self):
        self.assertEqual(self._minimum('Москва и москвичи'), 1)
        self.assertEqual(self._minimum('Друзья и дружба'), 1)

    def test_words_open_at_start_need_no_guess(self):
        from django.test import override_settings

        with override_settings(CENSORLY_OPEN_PRONOUNS=True):
            self.assertEqual(self._minimum('Мой друг Иван Лапшин'), 3)


@override_settings(CENSORLY_OPEN_PRONOUNS=True)
class CensorlyOpenTitleWinFixTests(TestCase):
    def _run(self, *args):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command('fix_censorly_open_title_wins', *args, stdout=out)
        return out.getvalue()

    def test_stuck_game_is_marked_solved(self):
        from games.models import Attempt, ChainTaskState, PlayerCompletedGame
        from games.puzzles.censorly.play import dump_state, load_state

        game, task, _hash, puzzle = _make_puzzle_task(title='Я и кот', body='Я жду кота.')
        cat = next(
            tok['lemma'] for tok in puzzle['title_tokens'] if tok.get('surface') == 'кот'
        )
        user = User.objects.create_user('cz_stuck', password='x')
        stuck = {
            'guesses': [{'word': 'кот', 'lemma': cat, 'hits': 2}],
            'revealed_lemmas': [cat], 'won': False,
        }
        winning = Attempt.manager.create(
            task=task, game=game, user=user, text='кот', status='Partial', points=0,
            state=dump_state(stuck),
        )
        later_state = dict(stuck, guesses=stuck['guesses'] + [{'word': 'ждать', 'lemma': 'ждать', 'hits': 1}])
        later = Attempt.manager.create(
            task=task, game=game, user=user, text='ждать', status='Partial', points=0,
            state=dump_state(later_state),
        )
        ChainTaskState.objects.create(
            task=task, game=game, game_mode='general', user=user,
            state=dump_state(later_state), last_attempt=later,
        )

        self.assertIn('Would fix 1 game(s)', self._run())
        winning.refresh_from_db()
        self.assertEqual(winning.status, 'Partial')

        self.assertIn('Fixed 1 game(s)', self._run('--apply'))
        winning.refresh_from_db()
        self.assertEqual(winning.status, 'Ok')
        self.assertGreater(winning.points, 0)
        row = ChainTaskState.objects.get(task=task, user=user)
        state = load_state(row.state)
        self.assertTrue(state['won'])
        self.assertEqual(len(state['guesses']), 1)
        self.assertEqual(row.last_attempt_id, winning.pk)
        # The win is rewritten as a step from the state before it.
        from games.puzzles.censorly.attempt_state import fold_states, is_step
        self.assertTrue(is_step(winning.state))
        self.assertEqual(fold_states([winning.state]), state)
        self.assertTrue(PlayerCompletedGame.objects.filter(user=user, task_group=task.task_group).exists())

        self.assertIn('Would fix 0 game(s)', self._run())


class CensorlyOfferSlotTests(TestCase):
    def test_deleting_an_accepted_offer_slot_returns_it_to_the_queue(self):
        from games.console.games.censorly import accept_censorly_offer, delete_censorly
        from games.models import CensorlyOffer

        game, task, _share_hash, _puzzle = _make_puzzle_task()
        game.tags = {'censorly_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        party = RandomCensorlyGame.objects.get(task_group=task.task_group)
        author = User.objects.create_user('censorly_offer_author', password='x')
        offer = CensorlyOffer.objects.create(user=author, party=party, status=CensorlyOffer.STATUS_SENT)

        offer = accept_censorly_offer(offer.pk)
        delete_censorly(offer.accepted_link_id)

        offer.refresh_from_db()
        self.assertEqual(offer.status, CensorlyOffer.STATUS_SENT)
        self.assertIsNone(offer.accepted_link_id)
        offer = accept_censorly_offer(offer.pk)
        self.assertEqual(GameTaskGroup.objects.get(pk=offer.accepted_link_id).number, '1')

    def test_accepting_tells_the_author_and_forgets_the_abyss_consent(self):
        from games.abyss.models import AbyssEntry
        from games.abyss.service import set_fallback
        from games.console.games.censorly import accept_censorly_offer
        from games.notifications.models import Notification

        game, task, _share_hash, _puzzle = _make_puzzle_task()
        game.tags = {'censorly_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        offer = self._sent_offer(task)
        set_fallback('censorly', offer, True)
        accept_censorly_offer(offer.pk)
        self.assertEqual(
            list(Notification.objects.filter(user=offer.user).values_list('kind', flat=True)), ['offer.accepted'],
        )
        self.assertFalse(AbyssEntry.objects.filter(kind='censorly', offer_id=offer.pk).exists())

    def _sent_offer(self, task):
        from games.models import CensorlyOffer

        party = RandomCensorlyGame.objects.get(task_group=task.task_group)
        author = User.objects.create_user('censorly_offer_{}'.format(uuid4().hex[:8]), password='x')
        return CensorlyOffer.objects.create(user=author, party=party, status=CensorlyOffer.STATUS_SENT)

    def test_offered_slot_keeps_its_article(self):
        from games.console.games.censorly import (
            CensorlySupportError,
            accept_censorly_offer,
            list_schedule_rows,
            replace_censorly_article,
        )

        game, task, _share_hash, _puzzle = _make_puzzle_task()
        game.tags = {'censorly_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        offer = accept_censorly_offer(self._sent_offer(task).pk)

        self.assertEqual([row.from_offer for row in list_schedule_rows()], [True])
        with patch('games.console.games.censorly.fetch_article'), \
                patch('games.console.games.censorly.puzzle_from_article'), \
                self.assertRaisesMessage(CensorlySupportError, 'предложена игроком'):
            replace_censorly_article(offer.accepted_link_id, 'Другая статья')

    def test_accept_refuses_an_article_already_in_the_schedule(self):
        from games.console.games.censorly import CensorlySupportError, accept_censorly_offer, defer_censorly

        game, task, _share_hash, _puzzle = _make_puzzle_task()
        game.tags = {'censorly_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        first = accept_censorly_offer(self._sent_offer(task).pk)
        defer_censorly(first.accepted_link_id)
        again = self._sent_offer(task)

        with self.assertRaisesMessage(CensorlySupportError, 'уже в расписании: отложенная №1'):
            accept_censorly_offer(again.pk)
