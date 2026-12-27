"""Homonym report: sentences, frozen choices, sense filter, Russian glosses."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from games.models import CensorlySenseChoice, GameTaskGroup
from games.ops.reports.evening import is_due, reports
from games.ops.reports.jev import JevUnavailable
from games.puzzles.censorly.article.homonyms import (
    H1_CONFIDENCE,
    REPORT_NAME,
    Asked,
    apply_stored_senses,
    glosses_by_lemma,
    iter_sentences,
    judge_homonyms,
    render_report,
    sentence_hash,
)
from games.puzzles.censorly.lexical.core import fold
from games.puzzles.censorly.lexical.reviewed import SENSE_ASSIGNMENTS
from games.puzzles.censorly.lexical.reviewed.table import SenseAssignmentTable
from games.tests.test_censorly import _make_puzzle_task


def _content(surface, lemma, token_id=1):
    return {
        'kind': 'content',
        'surface': surface,
        'display': surface,
        'lemma': lemma,
        'id': token_id,
        'initially_open': False,
    }


def _payload(*tokens):
    return {'title_tokens': [], 'body_tokens': list(tokens)}


class SentenceTests(SimpleTestCase):
    def test_split_hash_and_ordinal(self):
        tokens = [
            _content('Коса', 'коса', 1),
            {'kind': 'punct', 'surface': '.', 'display': '.'},
            _content('коса', 'коса', 2),
            {'kind': 'heading_break'},
            _content('Серп', 'серп', 3),
        ]
        sentences = iter_sentences(tokens)
        self.assertEqual(len(sentences), 3)
        self.assertEqual(sentence_hash(sentences[0]), sentence_hash(sentences[1]))
        self.assertNotEqual(sentence_hash(sentences[0]), sentence_hash(sentences[2]))


class LiParticleTests(SimpleTestCase):
    def test_hyphenated_name_stays_closed_and_the_particle_stays_open(self):
        def bare(surface, lemma):
            return {'kind': 'content', 'surface': surface, 'display': surface, 'lemma': lemma, 'id': 1}

        name = _payload(
            bare('Абу', 'абу'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            bare('ль', 'ль'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            bare('Фатх', 'фатх'),
        )
        particle = _payload(bare('ль', 'ль'))
        closed = apply_stored_senses(type('Task', (), {'pk': None})(), name)
        opened = apply_stored_senses(type('Task', (), {'pk': None})(), particle)
        self.assertFalse(closed['body_tokens'][2]['initially_open'])
        self.assertNotIn('initially_open', opened['body_tokens'][0])
        self.assertEqual(name['body_tokens'][2].get('initially_open'), None)

    def test_li_options_are_the_particle_and_the_name(self):
        from games.puzzles.censorly.article.homonyms import glosses_by_lemma, options_for

        glosses_by_lemma.cache_clear()
        options = options_for('ль', 'ль')
        self.assertEqual(
            [(item['id'], item['kind'], item['label']) for item in options],
            [('open:ль', 'open', 'частица'), ('closed:ль', 'closed', 'часть имени')],
        )


class StarEtaTests(SimpleTestCase):
    """Complaint #533: «Эта Стрельца» started open as the pronoun «эта»."""

    @staticmethod
    def _sentence(first, second, token_id=1):
        return [
            {'kind': 'stop', 'surface': first, 'display': first, 'lemma': 'этот', 'id': token_id},
            {'kind': 'space', 'surface': ' ', 'display': ' '},
            _content(second, fold(second), token_id + 1),
            {'kind': 'punct', 'surface': '.', 'display': '.'},
            {'kind': 'space', 'surface': ' ', 'display': ' '},
        ]

    def test_capital_eta_before_a_name_is_hidden_and_asked(self):
        from games.puzzles.censorly.article.homonyms import _collect, _mark_star_eta
        from games.puzzles.censorly.lexical.context import ETA_LETTER

        payload = _payload(
            *self._sentence('Эта', 'Стрельца', 1),
            *self._sentence('Эта', 'звезда', 3),
            *self._sentence('эта', 'Звезда', 5),
        )
        shown = apply_stored_senses(type('Task', (), {'pk': None})(), payload)
        star, pronoun, lower = shown['body_tokens'][0], shown['body_tokens'][5], shown['body_tokens'][10]
        self.assertEqual((star['kind'], star['lemma'], star['initially_open']), ('content', ETA_LETTER.marker, False))
        self.assertEqual(pronoun['kind'], 'stop')
        self.assertEqual(lower['kind'], 'stop')
        self.assertEqual(payload['body_tokens'][0]['kind'], 'stop')

        marked = _mark_star_eta(payload)
        self.assertEqual(marked, {1})
        asked = [item for _sentence, items in _collect(payload, ask_ids=marked) for item in items]
        eta = [item for item in asked if item.surface == 'эта']
        self.assertEqual(len(eta), 1)
        self.assertEqual(
            [(option['id'], option['kind']) for option in eta[0].options],
            [('closed:эта', 'closed'), ('open:эта', 'open')],
        )


class GlossCoverageTests(SimpleTestCase):
    def test_split_keeps_family_bars(self):
        self.assertEqual(
            SenseAssignmentTable._split('sense:immerse|fam:груж|груз'),
            ('sense:immerse', 'fam:груж|груз'),
        )

    def test_every_multi_sense_lemma_has_a_russian_gloss(self):
        glosses_by_lemma.cache_clear()
        table = glosses_by_lemma()
        missing = []
        for lemma, names in SENSE_ASSIGNMENTS.data.items():
            if len(names) < 2:
                continue
            got = {row.option: row.gloss_ru for row in table.get(fold(lemma), ())}
            for name in names:
                if not got.get(name):
                    missing.append((lemma, name))
        self.assertEqual(missing, [])
        self.assertTrue(any(row.option == 'знать²' and row.gloss_ru for row in table.get('знать', ())))


class SenseFilterTests(SimpleTestCase):
    def test_applied_sense_drops_the_other_roots_and_keeps_lexemes(self):
        from games.puzzles.censorly.lexical.deciders.analyzer import ANALYZER

        plain = ANALYZER.target('коса', article_lemma='коса')
        braid = ANALYZER.target('коса', article_lemma='коса', sense='sense:hair_braid')
        self.assertTrue(plain.roots)
        self.assertTrue(braid.roots)
        self.assertLess(braid.roots, plain.roots)
        self.assertTrue(all('sense:hair_braid' in structure for structure in braid.roots))
        self.assertEqual(braid.lexemes, plain.lexemes)


class DueTests(SimpleTestCase):
    def test_homonym_report_is_due_at_22_15_yerevan(self):
        # 18:15 UTC is 22:15 Asia/Yerevan and 21:15 Moscow.
        due = datetime(2026, 12, 17, 18, 15, tzinfo=timezone.utc)
        early = due - timedelta(minutes=1)
        late = due + timedelta(minutes=10)
        self.assertTrue(is_due(due, 22, 15))
        self.assertFalse(is_due(early, 22, 15))
        self.assertFalse(is_due(late, 22, 15))
        names = {report.name for report in reports()}
        self.assertIn(REPORT_NAME, names)
        homonym = next(report for report in reports() if report.name == REPORT_NAME)
        self.assertEqual((homonym.hour, homonym.minute), (22, 15))
        self.assertTrue(homonym.long)


class RenderTests(SimpleTestCase):
    def test_sections(self):
        def row(status, in_game, sentence, digest):
            return Asked(
                surface='коса',
                lemma='коса',
                ordinal=0,
                sentence_hash=digest,
                token_id=1,
                options=[{'id': 'sense:hair_braid', 'kind': 'sense', 'label': 'коса из волос'}],
                choice='sense:hair_braid',
                confidence=0.91,
                status=status,
                in_game=in_game,
                sentence=sentence,
            )

        text = render_report(
            [
                row('applied', True, 'Длинное предложение, где была «коса» и ещё много лишних слов.', 'game'),
                row('applied', False, 'Уже открыто: «коса».', 'late'),
                row('low_confidence', False, 'Сомнительно: «коса».', 'low'),
                row('error', False, 'Сбой: «коса».', 'err'),
            ],
            number='5',
            title='Русалка',
            reason='tick',
            seconds=1.2,
            jev_calls=1,
            jev_usd=0.001,
        )
        self.assertIn('«Русалка»', text)
        self.assertIn('1 в игру · 1 после открытия · 1 неуверенно · 1 не разобрано', text)
        self.assertIn('В игру', text)
        self.assertIn('коса → коса из волос', text)
        self.assertNotIn('Длинное предложение', text)
        self.assertIn('После открытия', text)
        self.assertIn('Уже открыто: «коса».', text)
        self.assertIn('Неуверенно', text)
        self.assertIn('0.91', text)
        self.assertIn('Не разобрано', text)
        self.assertIn('временный', text)
        self.assertIn('{:.2f}'.format(H1_CONFIDENCE), text)
        self.assertNotIn('Сводка', text)
        self.assertNotIn('нет', text)


def _linked_task(*, number='1', start='2099-01-01'):
    game, task, _share, _puzzle = _make_puzzle_task(title='Коса', body='На столе лежала коса.')
    GameTaskGroup.objects.filter(task_group=task.task_group).update(number=number)
    game.tags = {'censorly_publish_start': start} if start else {}
    game.save(update_fields=['tags'])
    return task


def _choice(task, tokens, *, choice, status, confidence=0.95, token_id=1, kind='sense'):
    digest = sentence_hash(tokens)
    surface = fold(tokens[0]['surface'])
    return CensorlySenseChoice.objects.create(
        task=task,
        sentence_hash=digest,
        token_id=token_id,
        surface=surface,
        stored_lemma=fold(tokens[0]['lemma']),
        ordinal=0,
        options=[{'id': choice, 'kind': kind, 'label': 'подпись'}],
        choice=choice,
        confidence=confidence,
        prompt='H1',
        status=status,
    )


class ApplyTests(TestCase):
    def test_two_senses_mark_the_second_lemma(self):
        task = _linked_task()
        tokens = [
            _content('коса', 'коса', 1),
            _content('коса', 'коса', 2),
            {'kind': 'punct', 'surface': '.', 'display': '.'},
        ]
        _choice(task, tokens, choice='sense:scythe', status='applied')
        row = _choice(task, tokens, choice='sense:hair_braid', status='applied')
        row.ordinal = 1
        row.save(update_fields=['ordinal'])
        payload = _payload(*tokens)
        fresh = apply_stored_senses(task, payload)
        lemmas = [tok['lemma'] for tok in fresh['body_tokens'] if tok['kind'] == 'content']
        senses = [tok.get('sense') for tok in fresh['body_tokens'] if tok['kind'] == 'content']
        self.assertEqual(sorted(lemmas), ['коса', 'коса²'])
        self.assertEqual(set(senses), {'sense:hair_braid', 'sense:scythe'})
        marked = next(tok for tok in fresh['body_tokens'] if tok.get('lemma') == 'коса²')
        self.assertEqual(marked['base_lemma'], 'коса')
        self.assertEqual(payload['body_tokens'][0]['lemma'], 'коса')

    def test_one_sense_keeps_the_lemma(self):
        task = _linked_task()
        tokens = [_content('коса', 'коса', 7), {'kind': 'punct', 'surface': '.', 'display': '.'}]
        _choice(task, tokens, choice='sense:hair_braid', status='applied', token_id=1)
        fresh = apply_stored_senses(task, _payload(*tokens))
        word = next(tok for tok in fresh['body_tokens'] if tok['kind'] == 'content')
        self.assertEqual(word['lemma'], 'коса')
        self.assertEqual(word['sense'], 'sense:hair_braid')
        self.assertNotIn('base_lemma', word)
        self.assertEqual(word['id'], 7)

    def test_match_ignores_token_id(self):
        task = _linked_task()
        stored = [_content('коса', 'коса', 1)]
        _choice(task, stored, choice='sense:hair_braid', status='applied', token_id=1)
        rebuilt = [_content('коса', 'коса', 99)]
        fresh = apply_stored_senses(task, _payload(*rebuilt))
        self.assertEqual(fresh['body_tokens'][0]['sense'], 'sense:hair_braid')

    def test_level1_replaces_the_stored_lemma(self):
        task = _linked_task()
        tokens = [_content('знать', 'знать')]
        _choice(task, tokens, choice='знать²', status='applied', kind='lemma')
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertEqual(fresh['body_tokens'][0]['lemma'], 'знать²')
        self.assertNotIn('sense', fresh['body_tokens'][0])

    def test_low_confidence_does_not_set_a_sense(self):
        task = _linked_task()
        tokens = [_content('коса', 'коса')]
        _choice(task, tokens, choice='sense:hair_braid', status='low_confidence', confidence=0.4)
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertNotIn('sense', fresh['body_tokens'][0])

    def test_choice_after_open_is_not_applied(self):
        task = _linked_task(start='2020-01-01')
        tokens = [_content('коса', 'коса')]
        _choice(task, tokens, choice='sense:hair_braid', status='applied')
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertNotIn('sense', fresh['body_tokens'][0])

    def test_choice_before_open_is_applied(self):
        task = _linked_task(start='2099-01-01')
        tokens = [_content('коса', 'коса')]
        _choice(task, tokens, choice='sense:hair_braid', status='applied')
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertEqual(fresh['body_tokens'][0]['sense'], 'sense:hair_braid')

    def test_missing_publish_date_applies_nothing(self):
        task = _linked_task(start='')
        tokens = [_content('коса', 'коса')]
        _choice(task, tokens, choice='sense:hair_braid', status='applied')
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertNotIn('sense', fresh['body_tokens'][0])

    def test_particle_choice_opens_the_name_particle(self):
        task = _linked_task()
        tokens = [
            _content('Абу', 'абу'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            _content('ль', 'ль'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            _content('Фатх', 'фатх'),
        ]
        row = _choice(task, [_content('ль', 'ль')], choice='open:ль', status='applied', kind='open')
        row.sentence_hash = sentence_hash(tokens)
        row.surface = 'ль'
        row.save(update_fields=['sentence_hash', 'surface'])
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertTrue(fresh['body_tokens'][2]['initially_open'])

    def test_name_choice_keeps_li_closed(self):
        task = _linked_task()
        tokens = [
            _content('Абу', 'абу'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            _content('ль', 'ль'),
            {'kind': 'punct', 'surface': '-', 'display': '-'},
            _content('Фатх', 'фатх'),
        ]
        row = _choice(task, [_content('ль', 'ль')], choice='closed:ль', status='applied', kind='closed')
        row.sentence_hash = sentence_hash(tokens)
        row.surface = 'ль'
        row.save(update_fields=['sentence_hash', 'surface'])
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertFalse(fresh['body_tokens'][2]['initially_open'])

    def test_admin_applies_after_open(self):
        task = _linked_task(start='2020-01-01')
        tokens = [_content('коса', 'коса')]
        _choice(task, tokens, choice='sense:scythe', status='admin')
        fresh = apply_stored_senses(task, _payload(*tokens))
        self.assertEqual(fresh['body_tokens'][0]['sense'], 'sense:scythe')


class JudgeTests(TestCase):
    def test_one_call_per_sentence_and_a_second_run_does_not_ask_again(self):
        task = _linked_task()
        payload = _payload(
            _content('коса', 'коса', 1),
            _content('коса', 'коса', 2),
            {'kind': 'punct', 'surface': '.', 'display': '.'},
        )
        calls = []

        def fake(_key, _state, questions):
            calls.append(sorted(questions))
            return {key: {'choice': 'o0', 'confidence': 0.95} for key in questions}, 120

        with patch('games.ops.reports.jev.jev', fake), patch('games.ops.reports.jev.require_key', return_value='k'):
            rows, stats = judge_homonyms(task, payload)
        self.assertEqual(calls, [['m0', 'm1']])
        self.assertEqual(stats['jev_calls'], 1)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.status == 'applied' and row.in_game for row in rows))
        self.assertEqual(CensorlySenseChoice.objects.filter(task=task).count(), 2)
        with patch('games.ops.reports.jev.jev', fake), patch('games.ops.reports.jev.require_key', return_value='k'):
            again, stats = judge_homonyms(task, payload)
        self.assertEqual(len(calls), 1)
        self.assertEqual(stats['jev_calls'], 0)
        self.assertEqual(len(again), 2)

    def test_error_is_asked_again_and_low_confidence_is_stored(self):
        task = _linked_task()
        payload = _payload(_content('коса', 'коса'), {'kind': 'punct', 'surface': '.', 'display': '.'})

        def low(_key, _state, questions):
            return {key: {'choice': 'o1', 'confidence': 0.2} for key in questions}, 10

        with patch('games.ops.reports.jev.jev', low), patch('games.ops.reports.jev.require_key', return_value='k'):
            rows, _stats = judge_homonyms(task, payload)
        self.assertEqual(rows[0].status, 'low_confidence')
        CensorlySenseChoice.objects.filter(task=task).update(status='error')
        with patch('games.ops.reports.jev.jev', low), patch('games.ops.reports.jev.require_key', return_value='k'):
            judge_homonyms(task, payload)
        self.assertEqual(CensorlySenseChoice.objects.filter(task=task, status='low_confidence').count(), 1)

    def test_missing_key_is_not_swallowed(self):
        task = _linked_task()
        payload = _payload(_content('коса', 'коса'), {'kind': 'punct', 'surface': '.', 'display': '.'})
        with patch('games.ops.reports.jev.require_key', side_effect=JevUnavailable('no key')):
            with self.assertRaises(JevUnavailable):
                judge_homonyms(task, payload)


class ComplaintHomonymTests(SimpleTestCase):
    def test_pary_is_asked_as_the_pair_or_steam(self):
        from games.puzzles.censorly.article.homonyms import options_for
        from games.puzzles.censorly.lexical.deciders.analyzer import ANALYZER
        from games.puzzles.censorly.lexical.deciders.matcher import MATCHER

        glosses_by_lemma.cache_clear()
        options = options_for('пары', 'пара')
        self.assertEqual(
            [(item['id'], item['label']) for item in options],
            [('пара', 'пара, два'), ('пар', 'пар, водяной пар')],
        )
        pair = ANALYZER.target('пары', article_lemma='пара')
        steam = ANALYZER.target('пары', article_lemma='пар')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('паровой'), pair), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('пара'), pair), 'lexeme')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('паровой'), steam), 'root')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('пара'), steam), '')

    def test_cote_divoire_does_not_open_from_the_animal(self):
        from games.puzzles.censorly.lexical.deciders.analyzer import ANALYZER
        from games.puzzles.censorly.lexical.deciders.matcher import MATCHER
        from games.puzzles.censorly.text.tokenize import tokenize_text

        def opens(phrase, guess, surface):
            tokens = tokenize_text(phrase)
            tok = next(item for item in tokens if item.get('surface') == surface)
            word = ANALYZER.target(tok['surface'], article_lemma=tok.get('lemma') or '')
            return MATCHER.relation(ANALYZER.guess(guess), word)

        phrase = "Кофе пришёл из Кот-д'Ивуара."
        self.assertEqual(opens(phrase, 'кот', 'Кот'), '')
        self.assertEqual(opens(phrase, 'далее', 'д'), '')
        self.assertEqual(opens(phrase, 'ивуара', 'Кот'), 'lexeme')
        self.assertEqual(opens(phrase, 'ивуара', 'д'), 'lexeme')
        self.assertEqual(opens(phrase, 'ивуара', 'Ивуара'), 'exact')
        nominative = 'Столица — Кот-д’Ивуар.'
        self.assertEqual(opens(nominative, 'кот', 'Кот'), '')
        self.assertEqual(opens(nominative, 'ивуар', 'Кот'), 'lexeme')
        self.assertEqual(opens(nominative, 'ивуар', 'Ивуар'), 'exact')
        cat = tokenize_text('Чёрный кот сидел на крыше.')
        animal = next(item for item in cat if item.get('surface') == 'кот')
        word = ANALYZER.target(animal['surface'], article_lemma=animal.get('lemma') or '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('кот'), word), 'exact')

    def test_uncertain_forms_are_asked_and_the_citation_is_not(self):
        from games.puzzles.censorly.article.homonyms import glosses_by_surface, options_for
        from games.puzzles.censorly.lexical.deciders.analyzer import ANALYZER
        from games.puzzles.censorly.lexical.deciders.matcher import MATCHER

        glosses_by_lemma.cache_clear()
        glosses_by_surface.cache_clear()
        grey = [('сера', 'сера'), ('серый', 'серый')]
        flower = [('цвет', 'цвет, окраска'), ('цветок', 'цветок')]
        ship = [('судно', 'корабль, судно'), ('суд', 'суд')]
        self.assertEqual([(item['id'], item['label']) for item in options_for('серы', 'сера')], grey)
        self.assertEqual([(item['id'], item['label']) for item in options_for('сера', 'сера')], [])
        for surface in ('цветов', 'цветам', 'цветами', 'цветах'):
            for lemma in ('цвет', 'цветок'):
                self.assertEqual(
                    [(item['id'], item['label']) for item in options_for(surface, lemma)],
                    flower,
                    surface,
                )
        self.assertEqual(options_for('цвет', 'цвет'), [])
        for surface in ('судов', 'судам', 'судами', 'судах'):
            for lemma in ('суд', 'судно'):
                self.assertEqual(
                    [(item['id'], item['label']) for item in options_for(surface, lemma)],
                    ship,
                    surface,
                )
        self.assertEqual(options_for('суд', 'суд'), [])
        self.assertEqual(options_for('судно', 'судно'), [])

        sulphur = ANALYZER.target('серы', article_lemma='сера')
        grey_word = ANALYZER.target('серы', article_lemma='серый')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('серый'), sulphur), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('сера'), grey_word), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('серый'), grey_word), 'lexeme')
