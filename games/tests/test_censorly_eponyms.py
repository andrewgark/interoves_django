"""Regression coverage for the approved Censorly eponym pairs."""

from django.test import SimpleTestCase

from games.puzzles.censorly.lexical.semantics import explain, opens

EPONYMS = (
    ('Ленин', 'ленинизм'),
    ('Менделеев', 'менделевий'),
    ('Нобель', 'нобелий'),
    ('Нобель', 'нобелевский'),
    ('Гёте', 'гётит'),
    ('Антонов', 'антоновский'),
    ('Клемент', 'клементина'),
    ('Бандера', 'бандеровщина'),
    ('Гитлер', 'гитлериана'),
    ('Фауст', 'фаустианство'),
    ('Свердлов', 'свердловский'),
    ('Пушкин', 'пушкинистика'),
    ('Фергюсон', 'фергусонит'),
)


class ApprovedEponymPairTests(SimpleTestCase):
    def test_pairs_open_in_both_directions(self):
        for name, derivative in EPONYMS:
            # In an article the person's name is capitalized.
            written = name[:1].upper() + name[1:]
            self.assertEqual(explain(name, derivative), 'proper')
            self.assertEqual(explain(derivative, written), 'proper')
            self.assertTrue(opens(name, derivative))
            self.assertTrue(opens(derivative, written))

    def test_pairs_support_inflected_forms(self):
        cases = (
            ('Ленина', 'ленинизма'),
            ('Менделееву', 'менделевием'),
            ('Нобеля', 'нобелием'),
            ('Гёте', 'гётитом'),
            ('Антонова', 'антоновским'),
            ('Клемента', 'клементиной'),
            ('Гитлера', 'гитлерианой'),
            ('Свердлова', 'свердловским'),
        )
        for name, derivative in cases:
            self.assertEqual(explain(name, derivative), 'proper')
            self.assertEqual(explain(derivative, name), 'proper')

    def test_disconnected_eponym_components_stay_apart(self):
        unrelated = (
            ('ленин', 'менделеев'),
            ('ленинизм', 'менделевий'),
            ('лоуренсий', 'нобелий'),
            # Untied 2026-12-19: Лоуренс is a given name too (Лоренс Аравийский).
            ('лоуренс', 'лоуренсий'),
            ('гётит', 'антоновский'),
        )
        for left, right in unrelated:
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')

        # пушкин is a legacy member of CLUSTERS; its eponym edge does not
        # connect the derivative to the separate adjective in PAIR_RELATIONS.
        self.assertFalse(opens('пушкинистика', 'пушкинский'))
        self.assertFalse(opens('пушкинский', 'пушкинистика'))

    def test_pairs_do_not_open_common_name_or_homonym_edges(self):
        unrelated = (
            ('Антон', 'антоновский'),
            ('Ленин', 'ленинист'),
            ('Гёте', 'гетитовый'),
        )
        for left, right in unrelated:
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')
