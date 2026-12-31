"""Regression tests for the approved one-word abbreviation aliases."""

from django.test import SimpleTestCase

from games.puzzles.censorly.lexical.context import DR_ANCIENT, LANGUAGE_LABELS
from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, matching_lemmas
from games.puzzles.censorly.lexical.semantics import explain, opens
from games.puzzles.censorly.text.tokenize import tokenize_text

APPROVED_ABBREVIATION_PAIRS = (
    ('килогерц', 'кгц'),
    ('мегагерц', 'мгц'),
    ('гигагерц', 'ггц'),
    ('терагерц', 'тгц'),
    ('килопаскаль', 'кпа'),
    ('мегапаскаль', 'мпа'),
    ('килоджоуль', 'кдж'),
    ('мегаджоуль', 'мдж'),
    ('мегабит', 'мбит'),
    ('гигабит', 'гбит'),
    ('гигабеккерель', 'гбк'),
    ('килобеккерель', 'кбк'),
    ('килокалория', 'ккал'),
    ('килоньютон', 'кн'),
    ('меганьютон', 'мн'),
    ('кандела', 'кд'),
    ('люкс', 'лк'),
    ('люмен', 'лм'),
    ('атмосфера', 'атм'),
    ('паскаль', 'па'),
    ('миллиграмм', 'мг'),
    ('микрограмм', 'мкг'),
    ('микрометр', 'мкм'),
    ('нанометр', 'нм'),
    ('милливольт', 'мв'),
    ('киловольт', 'кв'),
    ('килобайт', 'кбайт'),
    ('мегабайт', 'мбайт'),
    ('гигабайт', 'гбайт'),
    ('преподаватель', 'препод'),
    ('администратор', 'админ'),
    ('заместитель', 'зам'),
    ('заведующий', 'зав'),
    ('информация', 'инфа'),
    ('программа', 'прога'),
    ('лаборатория', 'лаба'),
)


class CensorlyAbbreviationAliasTests(SimpleTestCase):
    def test_all_approved_pairs_are_bidirectional_aliases(self):
        self.assertEqual(len(APPROVED_ABBREVIATION_PAIRS), 36)
        for full, abbreviation in APPROVED_ABBREVIATION_PAIRS:
            with self.subTest(full=full, abbreviation=abbreviation):
                self.assertEqual(explain(full, abbreviation), 'alias')
                self.assertEqual(explain(abbreviation, full), 'alias')
                self.assertTrue(opens(full, abbreviation))
                self.assertTrue(opens(abbreviation, full))

    def test_casefolding_and_yo_normalization_are_preserved(self):
        self.assertEqual(explain('КГЦ', 'Килогерц'), 'alias')
        self.assertEqual(explain('мГц', 'МЕГАГЕРЦ'), 'alias')

    def test_bit_and_byte_prefix_aliases_are_bidirectional(self):
        pairs = (
            ('килобит', 'кбит'),
            ('мегабит', 'мбит'),
            ('гигабит', 'гбит'),
            ('терабит', 'тбит'),
            ('петабит', 'пбит'),
            ('эксабит', 'эбит'),
            ('килобайт', 'кб'),
            ('мегабайт', 'мб'),
            ('гигабайт', 'гб'),
            ('терабайт', 'тб'),
            ('петабайт', 'пб'),
            ('эксабайт', 'эб'),
        )
        for full, abbreviation in pairs:
            with self.subTest(full=full, abbreviation=abbreviation):
                self.assertEqual(explain(full, abbreviation), 'alias')
                self.assertEqual(explain(abbreviation, full), 'alias')
                self.assertTrue(opens(full, abbreviation))
                self.assertTrue(opens(abbreviation, full))

    def test_bit_and_byte_aliases_do_not_cross_units_or_prefixes(self):
        for left, right in (
            ('тбит', 'тбайт'),
            ('мбит', 'мбайт'),
            ('мб', 'мбит'),
            ('тб', 'гб'),
            ('пбит', 'эбит'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

    def test_alias_groups_do_not_create_unwanted_transitivity(self):
        for left, right in (
            ('кгц', 'мегагерц'),
            ('кпа', 'мегапаскаль'),
            ('мг', 'микрограмм'),
            ('мед', 'информация'),
            ('препод', 'админ'),
            ('кд', 'люмен'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

    def test_existing_aliases_and_rejected_abbreviations_are_unchanged(self):
        for left, right in (
            ('ес', 'евросоюз'),
            ('универ', 'университет'),
            ('кг', 'килограмм'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'alias')
                self.assertEqual(explain(right, left), 'alias')

        for left, right in (
            ('вуз', 'высшее'),
            ('сми', 'средство'),
            ('рф', 'россия'),
            ('нато', 'организация'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

    def test_multiword_or_punctuated_expansions_are_not_added(self):
        self.assertFalse(opens('кгц', 'килогерц в секунду'))
        self.assertFalse(opens('зам.', 'заместитель'))


class CensorlyLanguageLabelRootTests(SimpleTestCase):
    def test_language_labels_open_from_the_whole_root_family(self):
        for guess, target in (
            ('франция', 'фр'),
            ('француз', 'фр'),
            ('англия', 'англ'),
            ('германия', 'нем'),
            ('немец', 'нем'),
            ('италия', 'итал'),
            ('испания', 'исп'),
            ('япония', 'яп'),
            ('украина', 'укр'),
            ('фр', 'франция'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertEqual(MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(target)), 'root')

    def test_homographic_stub_labels_open_only_as_labels(self):
        # «греч» is also греча (gen. pl.), «рус» русый, «франц» the name Франц:
        # гречка opened «др.-греч.», французский opened «Франц Кафка».
        labelled = tokenize_text(
            'Электрон (от др.-греч. ἤλεκτρον), Москва (рус. Москва), '
            'Париж (франц. Paris), слово (от др.-рус. слова).'
        )
        markers = {label: LANGUAGE_LABELS[label].marker for label in ('греч', 'рус', 'франц')}
        for guess, label in (
            ('греческий', 'греч'), ('греция', 'греч'), ('грек', 'греч'),
            ('русский', 'рус'), ('россия', 'рус'), ('русь', 'рус'),
            ('французский', 'франц'), ('франция', 'франц'),
        ):
            with self.subTest(guess=guess):
                self.assertIn(markers[label], matching_lemmas(labelled, guess))
        for guess in ('гречка', 'греча', 'русый', 'гречневый'):
            with self.subTest(ordinary=guess):
                self.assertFalse(matching_lemmas(labelled, guess) & set(markers.values()))
        plain = tokenize_text('Купили много греч. Франц Кафка писал по-немецки.')
        for guess in ('греческий', 'французский', 'франция'):
            with self.subTest(plain=guess):
                self.assertFalse(matching_lemmas(plain, guess))
        self.assertIn('греча', matching_lemmas(plain, 'гречка'))

    def test_homographic_stubs_do_not_inherit_the_country_family(self):
        for guess, target in (('китаец', 'кит'), ('кит', 'китай')):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(target)))
                self.assertFalse(opens(guess, target))

    def test_nem_guess_opens_the_german_family_where_the_article_has_the_label(self):
        labelled = tokenize_text('Слово (от нем. Koralle). Германия и немецкий язык.')
        self.assertTrue({'германия', 'немецкий'} <= matching_lemmas(labelled, 'нем'))
        plain = tokenize_text('Он был нем и глух. Германия и немецкий язык.')
        self.assertFalse({'германия', 'немецкий'} & matching_lemmas(plain, 'нем'))

    def test_article_labels_open_but_nem_contexts_stay_split(self):
        tokens = tokenize_text(
            'Париж (фр. Paris), Москва (рус. Москва), Берлин (нем. Berlin). '
            'Он нем и глух.'
        )
        self.assertIn('фр', matching_lemmas(tokens, 'франция'))
        self.assertTrue(matching_lemmas(tokens, 'россия'))
        self.assertEqual(
            matching_lemmas(tokens, 'германия'), {'__censorly_nem_german__'},
        )

    def test_homographic_labels_split_by_position(self):
        tokens = tokenize_text(
            'Пекин (кит. 北京), Анкара (тур. Ankara), Минск (бел. Мінск), '
            'кошка (от лат. felis), Лиссабон (порт. Lisboa), '
            'Копенгаген (дат. København). '
            'Там плавал синий кит. Мы купили тур. Корабль вошёл в порт. Нет дат.'
        )
        by_surface = {}
        for token in tokens:
            if token['kind'] == 'content':
                by_surface.setdefault(token['surface'], []).append(token['lemma'])
        for label in ('кит', 'тур', 'бел', 'лат', 'порт', 'дат'):
            with self.subTest(label=label):
                self.assertEqual(
                    by_surface[label][0], LANGUAGE_LABELS[label].marker,
                )
        for label in ('кит', 'тур', 'порт', 'дат'):
            with self.subTest(sentence_final=label):
                self.assertNotIn(by_surface[label][1], [item.marker for item in LANGUAGE_LABELS.values()])
        for guess, label in (
            ('китай', 'кит'), ('китаец', 'кит'), ('турция', 'тур'),
            ('белоруссия', 'бел'), ('латынь', 'лат'),
            ('португалия', 'порт'), ('дания', 'дат'),
        ):
            with self.subTest(guess=guess):
                self.assertIn(LANGUAGE_LABELS[label].marker, matching_lemmas(tokens, guess))
        for guess in ('китай', 'турция', 'португалия', 'дания'):
            with self.subTest(country=guess):
                self.assertFalse(
                    matching_lemmas(tokens, guess) - {item.marker for item in LANGUAGE_LABELS.values()},
                )
        for guess in ('гавань', 'турист', 'белый'):
            with self.subTest(ordinary=guess):
                self.assertFalse(
                    matching_lemmas(tokens, guess) & {item.marker for item in LANGUAGE_LABELS.values()},
                )


    def test_pol_is_polish_only_as_a_label(self):
        # Complaint #560 (Коперник): польша did not open «пол. Mikołaj Kopernik».
        marker = LANGUAGE_LABELS['пол'].marker
        tokens = tokenize_text(
            'Николай Коперник (пол. Mikołaj Kopernik) — польский астроном. '
            'Слово пришло через пол. kazarma. Карпаты, нем. Karpaten, пол., чеш. Karpaty.'
        )
        labels = [token['lemma'] for token in tokens if token['surface'] == 'пол']
        self.assertEqual(labels, [marker] * 3)
        for guess in ('польша', 'польский', 'поляк'):
            with self.subTest(guess=guess):
                self.assertIn(marker, matching_lemmas(tokens, guess))
        # The floor does not expand to польский, unlike «порт» or «кит»,
        # even where every «пол» of the article is the label.
        self.assertNotIn('польский', matching_lemmas(tokens, 'пол'))
        for text in (
            'Он упал на пол. Затем встал.', 'Мужской пол. Слово.',
            'Пейзаж перв. пол. XX века.', 'Эмблематы 2-й пол. XVI в.',
            'Аэропорт Миннеаполис/Сент-Пол. Этот город.',
        ):
            with self.subTest(ordinary=text):
                self.assertFalse(matching_lemmas(tokenize_text(text), 'польша'))

    def test_dr_before_a_hyphenated_language_reads_ancient(self):
        for text in (
            'Электрон (от др.-греч. ἤλεκτρον — янтарь).',
            'Слово (др. - рус. слово).',
        ):
            with self.subTest(text=text):
                tokens = tokenize_text(text)
                for guess in ('древний', 'древнего', 'др'):
                    self.assertIn(DR_ANCIENT.marker, matching_lemmas(tokens, guess))
                self.assertNotIn(DR_ANCIENT.marker, matching_lemmas(tokens, 'другой'))
        for text in ('Кошки, собаки и др. животные.', 'Город (др. название — Х) стоит.'):
            with self.subTest(text=text):
                tokens = tokenize_text(text)
                self.assertFalse(matching_lemmas(tokens, 'древний'))


class HomographLabelContextTests(SimpleTestCase):
    """«порт», «кит», «нём» mean a language only where the article uses the label."""

    def test_label_guess_opens_the_full_word_only_when_the_article_has_the_label(self):
        labelled = tokenize_text('Лиссабон (порт. Lisboa) — столица. Португальский язык. Морской порт.')
        self.assertIn('португальский', matching_lemmas(labelled, 'порт'))
        self.assertIn('порт', matching_lemmas(labelled, 'порт'))
        plain = tokenize_text('Морской порт города. Португальский язык распространён.')
        self.assertEqual(matching_lemmas(plain, 'порт'), {'порт'})
        self.assertNotIn('порт', matching_lemmas(plain, 'португальский'))

    def test_nem_and_kit_without_a_label_stay_ordinary_words(self):
        tokens = tokenize_text('Он думал о нём. Синий кит живёт в океане. Немецкий и китайский языки.')
        self.assertNotIn('немецкий', matching_lemmas(tokens, 'нём'))
        self.assertNotIn('немецкий', matching_lemmas(tokens, 'нем'))
        self.assertNotIn('китайский', matching_lemmas(tokens, 'кит'))
        labelled = tokenize_text('Название (от нем. Koralle) пришло. Немецкий учёный писал.')
        self.assertIn('немецкий', matching_lemmas(labelled, 'нем'))

    def test_honey_is_not_the_medical_abbreviation(self):
        tokens = tokenize_text('Мёд собирают пчёлы. Медицинский институт.')
        self.assertNotIn('медицинский', matching_lemmas(tokens, 'мёд'))
        self.assertNotIn('мед', matching_lemmas(tokens, 'медицинский'))


class HyphenHalfTests(SimpleTestCase):
    def test_hyphen_halves_open_from_their_full_form(self):
        tokens = tokenize_text('Юго-западный ветер, русско-японская война.')
        self.assertEqual(matching_lemmas(tokens, 'юг'), {'юго'})
        self.assertEqual(matching_lemmas(tokens, 'южный'), {'юго'})
        self.assertEqual(matching_lemmas(tokens, 'россия'), {'русско'})

    def test_linking_o_halves_open_from_their_base(self):
        # Жалобы #412, #413 (Онежское озеро).
        tokens = tokenize_text(
            'Волго-Балтийский и Беломорско-Балтийский каналы, Торгово-промышленная '
            'палата, Киево-Печерская лавра, Индо-Гангская равнина.'
        )
        self.assertEqual(matching_lemmas(tokens, 'волга'), {'волго'})
        self.assertEqual(matching_lemmas(tokens, 'волжский'), {'волго'})
        self.assertEqual(matching_lemmas(tokens, 'беломорский'), {'беломорско'})
        self.assertEqual(matching_lemmas(tokens, 'торговый'), {'торговый'})
        self.assertEqual(matching_lemmas(tokens, 'киев'), {'киево'})
        self.assertEqual(matching_lemmas(tokens, 'индийский'), {'индо'})
        self.assertFalse(matching_lemmas(tokens, 'индий'))

    def test_linking_o_needs_a_long_stem_and_the_right_part_of_speech(self):
        tokens = tokenize_text('Сино-тибетские языки, галло-романские говоры.')
        self.assertFalse(matching_lemmas(tokens, 'синий'))
        self.assertFalse(matching_lemmas(tokens, 'галлий'))
        self.assertIn('галло', matching_lemmas(tokens, 'галл'))

    def test_onego_is_the_onega_lake(self):
        tokens = tokenize_text('Онежское озеро (Оне́го) соединено с Онегой.')
        for guess in ('онега', 'онежский', 'онего'):
            with self.subTest(guess=guess):
                self.assertIn('оний', matching_lemmas(tokens, guess))

    def test_tele_and_mini_halves_are_not_body_or_pass(self):
        tokens = tokenize_text('Он вёл теле-шоу, а мини-юбка была в теле.')
        self.assertEqual(matching_lemmas(tokens, 'тело'), {'тело'})
        self.assertIn('__censorly_tele_prefix__', matching_lemmas(tokens, 'теле'))
        self.assertFalse(matching_lemmas(tokens, 'минуть'))
        self.assertFalse(matching_lemmas(tokens, 'миновать'))


class AliasInflectionTests(SimpleTestCase):
    def test_full_form_opens_in_any_case_and_abbreviation_only_as_written(self):
        tokens = tokenize_text('Масса 5 кг. Масса пяти килограммов. Путь 3 км, или трёх километров.')
        self.assertIn('килограмм', matching_lemmas(tokens, 'кг'))
        self.assertIn('кг', matching_lemmas(tokens, 'килограммов'))
        self.assertIn('километр', matching_lemmas(tokens, 'км'))
        self.assertNotIn('килограммовый', matching_lemmas(tokenize_text('килограммовый мешок'), 'кг'))

    def test_abbreviation_that_is_a_word_is_not_inflected(self):
        # «мед» stands for медицинский; the honey noun «мёда» is not it.
        self.assertFalse(matching_lemmas(tokenize_text('Ложка мёда.'), 'медицинский'))
        # A whale is not Chinese.
        self.assertFalse(matching_lemmas(tokenize_text('Китайского языка.'), 'кит'))


class LowercaseNameReadingTests(SimpleTestCase):
    def test_lowercase_word_is_not_a_given_name(self):
        tokens = tokenize_text('На поле стоял дом, а поля были пусты.')
        self.assertFalse(matching_lemmas(tokens, 'Полина'))
        # A capitalized occurrence may be the name; it still opens.
        self.assertTrue(matching_lemmas(tokenize_text('Её звали Поля.'), 'Полина'))

    def test_common_lemma_folding_onto_a_name_stays_closed(self):
        # Complaint 490: тема folds onto the nickname Тёма of Артём.
        self.assertFalse(matching_lemmas(tokenize_text('Он сменил тему.'), 'артем'))
        self.assertFalse(matching_lemmas(tokenize_text('Он написал роман.'), 'Ромка'))
        self.assertTrue(matching_lemmas(tokenize_text('Брат Тёма приехал.'), 'артем'))
        self.assertTrue(matching_lemmas(tokenize_text('Роман Петрович приехал.'), 'Ромка'))


class CentimetreOrSeeTests(SimpleTestCase):
    def test_unit_after_a_number_is_centimetre(self):
        tokens = tokenize_text('Длина 5 см, ширина 3 см.')
        self.assertTrue(matching_lemmas(tokens, 'сантиметр'))
        self.assertTrue(matching_lemmas(tokens, 'сантиметра'))
        self.assertFalse(matching_lemmas(tokens, 'смотреть'))

    def test_see_reference_opens_only_from_see(self):
        tokens = tokenize_text('Подробнее (см. ниже).')
        self.assertFalse(matching_lemmas(tokens, 'сантиметр'))
        self.assertTrue(matching_lemmas(tokens, 'смотреть'))
        self.assertTrue(matching_lemmas(tokens, 'см'))


class InflectedPartTests(SimpleTestCase):
    def test_parts_do_not_open_often(self):
        self.assertFalse(opens('части', 'часто'))
        self.assertFalse(opens('часто', 'части'))
        self.assertTrue(opens('части', 'часть'))


class CapitalAcronymTests(SimpleTestCase):
    """A short word in capitals that the dictionary reads as a common word is an acronym."""

    @staticmethod
    def _token(tokens, surface):
        return next(tok for tok in tokens if tok.get('surface') == surface)

    def test_acronym_opens_only_from_its_own_spelling(self):
        tokens = tokenize_text(
            'Летучие органические вещества (ЛОВ) опасны. Член ОПЕК. В рамках ОТО дыра.'
        )
        for surface in ('ЛОВ', 'ОПЕК', 'ОТО'):
            with self.subTest(surface=surface):
                tok = self._token(tokens, surface)
                self.assertEqual(tok['kind'], 'content')
                self.assertFalse(tok['initially_open'])
                self.assertTrue(matching_lemmas(tokens, surface.lower()) & {tok['lemma']})
        self.assertFalse(matching_lemmas(tokens, 'улов'))
        self.assertFalse(matching_lemmas(tokens, 'опека'))
        self.assertFalse(matching_lemmas(tokens, 'от'))

    def test_dictionary_abbreviations_aliases_and_capital_phrases_keep_their_reading(self):
        tokens = tokenize_text(
            'СССР и США. Объём 5 ГБ. Страны ЕС. На табличке: ПИТЬЕВАЯ ВОДА. '
            'Партия РОДИНА. МИДа. ИКИ АН СССР.'
        )
        for surface in ('СССР', 'США', 'ГБ', 'ЕС', 'ПИТЬЕВАЯ', 'ВОДА', 'РОДИНА', 'МИДа'):
            with self.subTest(surface=surface):
                self.assertFalse(self._token(tokens, surface)['lemma'].startswith('__censorly_'))
        self.assertTrue(self._token(tokens, 'АН')['lemma'].startswith('__censorly_acronym_'))

    def test_sentence_capitals_and_headings_are_untouched(self):
        tokens = tokenize_text('По данным ООН. От дома до улова.')
        self.assertEqual(self._token(tokens, 'От')['kind'], 'stop')
