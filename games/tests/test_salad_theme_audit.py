"""Theme cue, grid walk, Jev budget and the salad evening report."""
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from games.ops.reports.evening import is_due
from games.puzzles.salad.rules import trace_words, word_trie
from games.puzzles.salad.theme_audit import (
    FITS_MIN_CONFIDENCE,
    Audit,
    ThemeCue,
    Traced,
    full_form,
    judge,
    lexical_kind,
    render_report,
    salad_report,
    shown_verdict,
    theme_cue,
)


def _grid():
    cells = ['Ы'] * 16
    # ГЕН along the first row. КОТ down the diagonal. One А, so ААА cannot be traced.
    cells[0], cells[1], cells[2] = 'Г', 'Е', 'Н'
    cells[3], cells[6], cells[9] = 'К', 'О', 'Т'
    cells[15] = 'А'
    return tuple(cells)


class ThemeCueTests(SimpleTestCase):
    def test_prefix_suffix_and_ordinary_themes(self):
        prefix = theme_cue('Анти…')
        self.assertEqual(prefix.kind, 'prefix')
        self.assertEqual(prefix.fragment, 'АНТИ')
        self.assertEqual(full_form(prefix, 'ГЕН'), 'антиген')

        dotted = theme_cue('сверх...')
        self.assertEqual(dotted.kind, 'prefix')
        self.assertEqual(full_form(dotted, 'звук'), 'сверхзвук')

        suffix = theme_cue('...ход')
        self.assertEqual(suffix.kind, 'suffix')
        self.assertEqual(suffix.fragment, 'ХОД')
        self.assertEqual(full_form(suffix, 'ЛУНО'), 'луноход')

        phrase = theme_cue('Поднять ...')
        self.assertEqual(phrase.kind, 'theme')
        self.assertEqual(full_form(phrase, 'РУКУ'), 'руку')

        cities = theme_cue('Города России')
        self.assertEqual(cities.kind, 'theme')
        self.assertEqual(cities.fragment, '')

    def test_the_report_is_due_at_22_yerevan(self):
        # 22:00 Yerevan is 21:00 Moscow, which is 18:00 UTC.
        moment = datetime(2026, 12, 11, 18, 0, tzinfo=dt_timezone.utc)
        before = datetime(2026, 12, 11, 17, 59, tzinfo=dt_timezone.utc)
        report = salad_report()
        self.assertEqual(report.name, 'salad_theme')
        self.assertTrue(report.long)
        self.assertTrue(is_due(moment, report.hour, report.minute))
        self.assertFalse(is_due(before, report.hour, report.minute))


class TraceTests(SimpleTestCase):
    def test_diagonal_is_a_path_and_a_cell_is_not_reused(self):
        grid = _grid()
        found = trace_words(grid, word_trie(['ГЕН', 'КОТ', 'ААА', 'ГЕ']), min_length=3)
        self.assertEqual(found, {'ГЕН', 'КОТ'})

    def test_a_short_word_stays_out_when_the_minimum_is_three(self):
        grid = _grid()
        found = trace_words(grid, word_trie(['ГЕ', 'ГЕН']), min_length=3)
        self.assertEqual(found, {'ГЕН'})


class LexicalTests(SimpleTestCase):
    def test_a_lemma_a_name_and_noise_stay_apart(self):
        self.assertEqual(lexical_kind('стол'), 'lemma')
        self.assertEqual(lexical_kind('москва'), 'name')
        self.assertEqual(lexical_kind('ыыыы'), 'noise')
        self.assertEqual(lexical_kind('ыыыы', frequency=40), 'lemma')


class JudgeTests(SimpleTestCase):
    def test_a_tight_budget_leaves_the_rest_unchecked_and_asks_the_answers_first(self):
        cue = ThemeCue('theme', 'Столовые приборы', '')
        rows = [
            Traced('ВИЛКА', 1, 10, 'lemma'),
            Traced('ЛОЖКА', 1, 10, 'lemma'),
            Traced('НОЖ', 1, 10, 'lemma', category='answer'),
        ]
        audit = Audit(cue=cue, rows=rows)
        calls = []

        def fake_jev(key, state, questions):
            calls.append(list(questions))
            return {qid: {'choice': 'fits', 'confidence': 0.95} for qid in questions}, 100

        with patch('games.puzzles.salad.theme_audit.jev', fake_jev), \
                patch('games.puzzles.salad.theme_audit.require_key', return_value='k'), \
                patch('games.puzzles.salad.theme_audit.BATCH', 1), \
                patch('games.puzzles.salad.theme_audit.TOKEN_FIXED', 1), \
                patch('games.puzzles.salad.theme_audit.TOKEN_PER_WORD', 0), \
                patch('games.puzzles.salad.theme_audit.JEV_USD_PER_INPUT', 1):
            # One call costs the whole budget, so the answer is asked and the rest wait.
            judge(audit, max_usd=1, cache=SimpleNamespace(lookup=lambda keys: {}, add=lambda rows: None))
        self.assertEqual(calls[0], ['w0'])
        self.assertEqual(rows[2].verdict, 'fits')
        self.assertEqual(audit.unchecked, 2)
        self.assertIn('не проверено 2', audit.notes)

    def test_a_low_confidence_fit_is_shown_as_borderline(self):
        row = Traced('ВИЛКА', 1, 10, 'lemma', verdict='fits', confidence=FITS_MIN_CONFIDENCE - 0.01)
        self.assertEqual(shown_verdict(row), 'borderline')


class RenderTests(SimpleTestCase):
    def test_sections_follow_the_report_order(self):
        cue = ThemeCue('prefix', 'Анти…', 'АНТИ')
        rows = [
            Traced('ГЕН', 1, 40, 'lemma', verdict='fits', confidence=0.95, asked=True),
            Traced('ТЕЛ', 2, 0, 'lemma', verdict='fits', confidence=0.91, asked=True),
            Traced('МИР', 1, 12, 'lemma', verdict='borderline', confidence=0.6, asked=True),
            Traced('ТЕЗА', 1, 20, 'lemma', category='answer', verdict='not_theme', confidence=0.9, asked=True),
            Traced('МОСКВА', 1, 5, 'name'),
        ]
        text = render_report(Audit(cue=cue, rows=rows, unchecked=3), number='11', reason='scheduled', seconds=1.2)
        game = text.index('По теме, словарь игры')
        level2 = text.index('По теме, игра такого слова не знает')
        border = text.index('На грани')
        answers = text.index('Ответы, которые не признаны')
        summary = text.index('Сводка')
        self.assertLess(game, level2)
        self.assertLess(level2, border)
        self.assertLess(border, answers)
        self.assertLess(answers, summary)
        self.assertIn('ГЕН → антиген', text)
        self.assertIn('ТЕЛ → антител', text)
        self.assertIn('ТЕЗА → антитеза', text)
        self.assertIn('не проверено 3', text)
        self.assertIn('временный', text)
        self.assertNotIn('МОСКВА', text.split('Сводка')[0].split('Ответы')[-1])
