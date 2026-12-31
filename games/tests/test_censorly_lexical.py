"""Precision tests for the gameplay matcher (``lexical.match``)."""

from __future__ import annotations

import csv
from pathlib import Path

from django.test import SimpleTestCase

from games.puzzles.censorly.article.redact import lemmas_matching_guess
from games.puzzles.censorly.lexical.match import matching_lemmas
from games.puzzles.censorly.lexical.match.rootbank import structures_of
from games.puzzles.censorly.lexical.semantics import explain, opens
from games.puzzles.censorly.text.normalize import lemma_of, normalize_surface
from games.puzzles.censorly.text.tokenize import build_puzzle_payload, tokenize_text


def _has_sense(lemma, sense):
    return any(
        sense in structure
        and any(not part.startswith('sense:') for part in structure)
        for structure in structures_of(lemma)
    )


def _sense_set(lemma):
    return {
        part
        for structure in structures_of(lemma)
        for part in structure
        if part.startswith('sense:')
    }


class ReviewedSemanticSplitTests(SimpleTestCase):
    """Keep the meaning splits reviewed in the root-family audit separate."""

    def test_dialogue_split_families_have_distinct_game_roots(self):
        pairs = (
            ('строительство', 'устройство'),
            ('видеть', 'ненависть'),
            ('найти', 'идти'),
            ('найти', 'произойти'),
            ('жизнь', 'животное'),
            ('горький', 'гореть'),
            ('ведать', 'ведомство'),
            ('ряд', 'подрядчик'),
            ('течь', 'втачивать'),
            ('нести', 'отношение'),
            ('год', 'погода'),
            ('мать', 'наматывать'),
            ('держать', 'дёргать'),
            ('дело', 'действие'),
            ('поддержка', 'задержанный'),
            ('двойня', 'двойник'),
        )
        for left, right in pairs:
            left_roots = set(structures_of(left))
            right_roots = set(structures_of(right))
            self.assertTrue(left_roots, f'no roots for {left}')
            self.assertTrue(right_roots, f'no roots for {right}')
            self.assertTrue(left_roots.isdisjoint(right_roots), f'{left} / {right}')

    def test_manner_obrazom_does_not_open_from_image(self):
        # A confirmed report: изображались opened «образом» (таким образом).
        # The instrumental is the manner by context. Образ also means an image,
        # but изображение is a separate sense since complaint #549.
        text = 'Таким образом, он выделяет образа вещи.'
        self.assertNotIn('__censorly_obraz_manner__', matching_lemmas(tokenize_text(text), 'изображались'))
        self.assertNotIn('образ', matching_lemmas(tokenize_text(text), 'изображения'))
        self.assertIn('образ', matching_lemmas(tokenize_text(text), 'образы'))
        self.assertEqual(
            matching_lemmas(tokenize_text(text), 'образ'), {'образ', '__censorly_obraz_manner__'},
        )

    def test_degree_mere_opens_only_from_mera(self):
        # Complaint #552 (Эльбрус): размерам opened «мере» (по мере увеличения высоты).
        text = 'По мере подъёма, по крайней мере, меняются размеры и меры.'
        tokens = tokenize_text(text)
        for guess in ('размерам', 'измерение', 'мерить'):
            with self.subTest(guess=guess):
                self.assertNotIn('__censorly_mera_degree__', matching_lemmas(tokens, guess))
        self.assertIn('размер', matching_lemmas(tokens, 'размерам'))
        self.assertIn('__censorly_mera_degree__', matching_lemmas(tokens, 'мера'))
        self.assertIn('мера', matching_lemmas(tokens, 'мера'))

    def test_complaints_541_559_562_stay_closed_in_their_sentences(self):
        # #541 (Пряник): местах opened «местного»; место and местный are
        # separate senses, местный still opens местность and предместье.
        tokens = tokenize_text('Пряник местного изготовления продают в разных местах.')
        self.assertNotIn('местный', matching_lemmas(tokens, 'местах'))
        self.assertIn('место', matching_lemmas(tokens, 'место'))
        for guess in ('местность', 'предместье', 'местечковый'):
            with self.subTest(local=guess):
                self.assertIn('местный', matching_lemmas(tokens, guess))
        # #559 (Омар Хайям): поразил opened the scholar «Рази» read as разить.
        tokens = tokenize_text('Статуи учёных: Авиценны, Бируни, Закарии Рази (Рейз) и Омара Хайяма.')
        for guess in ('поразил', 'разить', 'разя'):
            with self.subTest(razi=guess):
                self.assertFalse(matching_lemmas(tokens, guess) & {'разить', 'рази'})
        self.assertTrue(matching_lemmas(tokens, 'рази'))
        # #562 (Парус): укрытие opened «кроя» through the gerund of крыть.
        tokens = tokenize_text('Парус не требует сложного кроя и суперсовременных материалов.')
        for guess in ('укрытие', 'крыть', 'покрытие'):
            with self.subTest(kroya=guess):
                self.assertFalse(matching_lemmas(tokens, guess))
        for guess in ('крой', 'кроить', 'выкройка'):
            with self.subTest(cut=guess):
                self.assertIn('крой', matching_lemmas(tokens, guess))

    def test_reported_censorly_false_positives_stay_closed(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for guess, target in (
            ('приводит', 'извести'),
            ('цветы', 'цвета'),
            ('сознание', 'познавательный'),
            ('успех', 'успели'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(target)))

    def test_data_forms_do_not_open_give_through_the_participle(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for left, right in (('данным', 'давать'), ('давать', 'данным'), ('данный', 'дать')):
            self.assertFalse(MATCHER.relation(ANALYZER.target(left), ANALYZER.target(right)), f'{left}/{right}')
        self.assertTrue(MATCHER.relation(ANALYZER.target('данным'), ANALYZER.target('данные')))
        self.assertTrue(MATCHER.relation(ANALYZER.target('дан'), ANALYZER.target('дать')))

    def test_rod_family_keeps_breed_revival_and_birth_apart(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for left, right in (
            ('порода', 'породистый'), ('порода', 'породный'),
            ('возрождение', 'возродить'), ('вырождение', 'выродок'),
            ('зародыш', 'зарождение'), ('породить', 'порождение'),
            ('род', 'родовитый'), ('родить', 'рождение'),
        ):
            self.assertTrue(MATCHER.relation(ANALYZER.target(left), ANALYZER.target(right)), f'{left}/{right}')
        for left, right in (
            ('порода', 'возрождения'), ('порода', 'рождение'),
            ('порода', 'породить'), ('возрождение', 'рождение'),
            ('зародыш', 'роды'),
        ):
            self.assertFalse(MATCHER.relation(ANALYZER.target(left), ANALYZER.target(right)), f'{left}/{right}')

    def test_sense_review_queue_is_current(self):
        from games.puzzles.censorly.lexical.senses import unsensed_split_family_lemmas

        queue = (
            Path(__file__).resolve().parents[1]
            / 'puzzles' / 'censorly' / 'lexical' / 'data' / 'sense_review_queue.tsv'
        )
        with queue.open(encoding='utf-8', newline='') as stream:
            listed = {(row['family'], row['lemma']) for row in csv.DictReader(stream, delimiter='\t')}
        found = unsensed_split_family_lemmas()
        rerun = 'rerun games.puzzles.censorly.offline.tools.sense_review_queue'
        self.assertFalse(sorted(found - listed)[:20], f'unreviewed lemmas of split families; {rerun}')
        self.assertFalse(sorted(listed - found)[:20], f'resolved lemmas still queued; {rerun}')

    def test_sense_review_queue_decisions(self):
        for left, right in (
            ('перемещение', 'переместить'), ('смещение', 'сместить'), ('учитывать', 'учет'),
            ('считать', 'счет'), ('рассчитать', 'расчет'), ('отсчитывать', 'отсчет'),
            ('честь', 'честный'), ('честность', 'почет'), ('отчетливый', 'четкий'),
            ('столько', 'настолько'), ('выйти', 'выходить'), ('выход', 'выйти'),
            ('прийти', 'приходить'), ('уйти', 'уходить'), ('пройти', 'проходить'),
            ('голова', 'обезглавить'), ('заголовок', 'заглавие'), ('честь', 'причт'),
            ('кровь', 'бескровный'), ('считать', 'считаться'), ('счесть', 'считать'),
            ('приотворить', 'затворить'), ('конь', 'коник'), ('нежный', 'нежить'),
            ('ворота', 'воротный'), ('праздновать', 'отпраздновать'), ('жатва', 'пожинать'),
            ('голод', 'проголодаться'), ('глодать', 'обгладывать'), ('год', 'годичный'),
            ('уборка', 'убирать'), ('год', 'годовой'), ('путь', 'путник'), ('взятка', 'взяточник'),
            ('нападение', 'напасть'), ('женатый', 'жениться'), ('сутки', 'суточный'),
            ('выбор', 'выбрать'), ('граница', 'пограничный'), ('успех', 'успешный'),
            ('утверждение', 'утверждать'), ('сверстник', 'сверстница'),
            ('похороны', 'перезахоронить'), ('расход', 'израсходовать'),
            ('найти', 'нашли'), ('дело', 'делать'), ('деятельность', 'деяние'), ('подделка', 'поддельный'), ('бездельник', 'безделье'), ('одеяло', 'пододеяльник'), ('появление', 'появиться'), ('являться', 'явиться'),
            ('синева', 'синий'), ('вооруженный', 'невооруженный'), ('хватить', 'нехватка'),
            ('судьба', 'суждено'), ('покоиться', 'покоящийся'), ('строить', 'недостроенный'), ('высокий', 'выше'), ('поддерживать', 'поддерживаться'),
            ('распределение', 'распределенный'), ('развитие', 'развитый'), ('известить', 'известие'), ('назвать', 'называть'), ('назвать', 'название'), ('образовать', 'образование'),
            ('разделить', 'разделение'), ('требовать', 'требоваться'),
            ('поселение', 'поселок'), ('начало', 'начальный'),
            ('понедельник', 'понедельничный'), ('строка', 'построчный'), ('строка', 'строчка'), ('строчка', 'прострочить'), ('поведение', 'поведенческий'), ('трус', 'трусость'), ('близкий', 'поблизости'),
            ('отечество', 'соотечественник'), ('отец', 'отчим'), ('жалость', 'сожаление'),
            ('честный', 'почтенным'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
        for left, right in (
            ('близкий', 'близнец'), ('только', 'столько'), ('заметить', 'смета'),
            ('сметливый', 'заметить'), ('пол', 'подполье'), ('сыпать', 'сыпь'),
            ('поместить', 'помещик'), ('петь', 'петушиться'), ('четкий', 'читать'),
            ('пожалуйста', 'жалость'), ('предыдущий', 'идти'),
            ('учитывать', 'считать'), ('отсчет', 'счет'), ('отсчет', 'учет'), ('учет', 'счет'),
            ('перечень', 'считаться'), ('смещение', 'перемещение'), ('расчет', 'счет'),
            ('отчет', 'счет'), ('зачет', 'счет'), ('честить', 'честь'),
            ('покрыть', 'бескровный'), ('глава', 'голова'), ('считаться', 'счет'),
            ('творить', 'приотворить'), ('конец', 'коник'), ('вращение', 'воротный'),
            ('пригодный', 'годичный'), ('годный', 'негодование'), ('опустошить', 'отпраздновать'),
            ('нажать', 'пожинать'), ('гладкий', 'обгладывать'), ('вежливый', 'невежество'),
            ('собор', 'прихожая'), ('уборка', 'убор'), ('пригодный', 'пригожий'),
            ('твердый', 'утверждать'), ('возникнуть', 'проникнуть'), ('гром', 'огромный'),
            ('крест', 'окрестность'), ('пища', 'впитать'), ('пятка', 'опять'),
            ('добрый', 'одобрить'), ('сторож', 'осторожный'), ('дать', 'удалой'),
            ('прыскать', 'отпрыск'), ('наслать', 'нашли'), ('деятельность', 'делать'), ('деятельность', 'дело'), ('сделка', 'делать'), ('подделка', 'делать'), ('изделие', 'делать'), ('поделка', 'делать'), ('проделка', 'проделать'),
            ('отделка', 'отдел'), ('безделье', 'дело'), ('развитый', 'свита'), ('назвать', 'вызвать'), ('требовать', 'теребить'),
            ('начальник', 'начальный'), ('голый', 'голень'), ('страдать', 'беспристрастный'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')

    def test_sense_members_of_one_family_share_a_root(self):
        """Within a sense, lemmas of one dictionary family must be linked by roots.

        Lemmas open each other only when root and sense both match. The
        rootbank splits some families by spelling (рассчитать root:read,
        расчет root:чет), which silently breaks a sense apart; give such a
        sense one root in ``data/sense_roots.tsv``.
        """
        from collections import defaultdict

        from games.puzzles.censorly.lexical.core import fold
        from games.puzzles.censorly.lexical.senses import SENSES
        from games.puzzles.censorly.lexical.sources import KUZNETSOVA

        families = defaultdict(set)
        for lemma, _root, family in KUZNETSOVA.rows():
            families[fold(lemma)].add(family)
        groups = defaultdict(dict)
        for lemma in SENSES:
            by_sense = defaultdict(set)
            for structure in structures_of(lemma):
                root = tuple(part for part in structure if not part.startswith('sense:'))
                for part in structure:
                    if part.startswith('sense:'):
                        by_sense[part].add(root)
            for sense, roots in by_sense.items():
                for family in families.get(lemma, ()):
                    groups[sense, family][lemma] = roots

        broken = []
        for key, members in groups.items():
            parent = {}

            def find(item):
                while parent.setdefault(item, item) != item:
                    item = parent[item]
                return item

            for roots in members.values():
                first, *rest = roots
                for root in rest:
                    parent[find(root)] = find(first)
                find(first)
            components = defaultdict(list)
            for lemma, roots in members.items():
                components[find(next(iter(roots)))].append(lemma)
            if len(components) > 1:
                broken.append((key, {'+'.join(root): sorted(ls)[:3] for root, ls in components.items()}))
        self.assertFalse(sorted(broken)[:10])

    def test_sense_orphan_queue_is_current(self):
        from games.puzzles.censorly.offline.tools.sense_review_queue import ORPHAN_QUEUE, orphan_lemmas

        with ORPHAN_QUEUE.open(encoding='utf-8', newline='') as stream:
            listed = {(row['root'], row['lemma']) for row in csv.DictReader(stream, delimiter='\t')}
        found = orphan_lemmas()
        rerun = 'rerun games.puzzles.censorly.offline.tools.sense_review_queue'
        self.assertFalse(sorted(found - listed)[:20], f'unreviewed orphans of fully sensed families; {rerun}')
        self.assertFalse(sorted(listed - found)[:20], f'resolved orphans still queued; {rerun}')

    def test_reviewed_family_remainders_name_split_families(self):
        from games.puzzles.censorly.lexical.senses import reviewed_family_remainders, split_families

        stale = set(reviewed_family_remainders()) - split_families()
        self.assertFalse(sorted(stale), 'sense_family_remainders.tsv names a family that is not split')

    def test_two_family_senses_are_assigned_to_distinct_clusters(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER
        from games.puzzles.censorly.lexical.splits import CLUSTERS

        clusters = {lemma: name for name, lemmas in CLUSTERS for lemma in lemmas}
        family_review = (
            Path(__file__).resolve().parents[1]
            / 'puzzles' / 'censorly' / 'lexical' / 'data' / 'root_family_review.tsv'
        )
        with family_review.open(encoding='utf-8', newline='') as stream:
            family = next(
                row for row in csv.DictReader(stream, delimiter='\t')
                if row['root_family'] == 'дв'
            )
        self.assertTrue(set(family['lemmas'].split(',')) <= clusters.keys())
        self.assertEqual(clusters['двойня'], 'sense:twin_birth')
        self.assertEqual(clusters['двойняшка'], 'sense:twin_birth')
        self.assertEqual(clusters['двойник'], 'sense:lookalike')
        self.assertEqual(clusters['два'], 'sense:two')
        self.assertEqual(clusters['двойной'], 'sense:two')

        self.assertTrue(_has_sense('двойня', 'sense:twin_birth'))
        self.assertTrue(_has_sense('двойник', 'sense:lookalike'))
        self.assertFalse(MATCHER.relation(ANALYZER.guess('двойня'), ANALYZER.target('двойник')))
        self.assertFalse(MATCHER.relation(ANALYZER.guess('двойник'), ANALYZER.target('двойня')))
        self.assertTrue(MATCHER.relation(ANALYZER.guess('двойня'), ANALYZER.target('двойняшка')))
        self.assertTrue(MATCHER.relation(ANALYZER.guess('двойник'), ANALYZER.target('двойниковый')))

    def test_binding_and_contact_senses_are_separate(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        self.assertTrue(_has_sense('привязать', 'sense:binding'))
        self.assertTrue(_has_sense('связываться', 'sense:contact'))
        self.assertFalse(MATCHER.relation(
            ANALYZER.guess('связывалась'), ANALYZER.target('привязаны', article_lemma='привязать'),
        ))
        self.assertFalse(MATCHER.relation(
            ANALYZER.guess('привязаны'), ANALYZER.target('связывалась', article_lemma='связываться'),
        ))
        self.assertTrue(MATCHER.relation(ANALYZER.guess('вязать'), ANALYZER.target('привязать')))
        self.assertTrue(MATCHER.relation(ANALYZER.guess('связываться'), ANALYZER.target('связаться')))
        self.assertTrue(MATCHER.relation(ANALYZER.guess('вязать'), ANALYZER.target('связь')))

    def test_arabic_digits_open_their_cardinal_words_in_gameplay(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for digit, cardinal in (
            ('0', 'ноль'), ('1', 'один'), ('2', 'два'), ('3', 'три'),
            ('4', 'четыре'), ('5', 'пять'), ('6', 'шесть'), ('7', 'семь'),
            ('8', 'восемь'), ('9', 'девять'), ('10', 'десять'),
        ):
            with self.subTest(digit=digit):
                self.assertTrue(MATCHER.relation(ANALYZER.guess(digit), ANALYZER.target(cardinal)))
                self.assertTrue(MATCHER.relation(ANALYZER.guess(cardinal), ANALYZER.target(digit)))

    def test_west_fate_and_small_boy_senses_are_separate(self):
        for lemma in ('запад', 'западный', 'западник', 'западнический'):
            self.assertTrue(_has_sense(lemma, 'sense:review_west'))
        self.assertTrue(_has_sense('суд', 'sense:court'))
        for lemma in ('судьба', 'суженый'):
            self.assertTrue(_has_sense(lemma, 'sense:fate'))
        for lemma in ('малый', 'маленький'):
            self.assertTrue(_has_sense(lemma, 'sense:review_small'))
        for lemma in ('мальчик', 'малыш'):
            self.assertTrue(_has_sense(lemma, 'sense:review_boy'))

    def test_ending_law_and_lace_rotation_senses_are_separate(self):
        self.assertTrue(_has_sense('закон', 'sense:review_law'))
        for lemma in ('закончить', 'законченный', 'заканчиваться'):
            self.assertTrue(_has_sense(lemma, 'sense:review_end'), lemma)
        for lemma, sense in (
            ('круг', 'sense:review_circle'), ('кружить', 'sense:review_rotation'),
            ('кружево', 'sense:review_lace'), ('кружевной', 'sense:review_lace'),
            ('гора', 'sense:mountain'), ('нагорный', 'sense:mountain'),
            ('угорать', 'sense:fumes'), ('угореть', 'sense:fumes'),
            ('гореть', 'sense:burn'),
        ):
            self.assertTrue(_has_sense(lemma, sense))

    def test_head_fish_and_firebrand_families_are_separate(self):
        for lemma, sense in (
            ('голова', 'sense:review_head'), ('главный', 'sense:review_leadership'),
            ('голавль', 'sense:review_fish'), ('голавлевый', 'sense:review_fish'),
            ('головешка', 'sense:firebrand'), ('головневый', 'sense:smut'),
        ):
            self.assertTrue(_has_sense(lemma, sense))
        self.assertTrue({'sense:firebrand', 'sense:smut'} <= _sense_set('головня'))

    def test_key_and_spring_keep_separate_readings(self):
        self.assertEqual(_sense_set('ключ'), {'sense:key', 'sense:key_spring'})
        self.assertTrue(_has_sense('ключник', 'sense:key'))

    def test_essence_existence_and_presence_are_separate(self):
        self.assertTrue(_has_sense('сущность', 'sense:essence'))
        self.assertTrue(_has_sense('существовать', 'sense:existence'))
        self.assertTrue(_has_sense('присутствие', 'sense:presence'))
        # «суть» (essence) and «существо» (essence, creature) do not open
        # существовать; the verb «суть» reaches быть through pymorphy.
        self.assertEqual(_sense_set('суть'), {'sense:essence'})
        self.assertEqual(_sense_set('существо'), {'sense:essence', 'sense:creature'})

    def test_ability_aid_extortion_and_seeking_are_separate(self):
        expected = {
            'мочь': 'sense:can_v',
            'помогать': 'sense:assist',
            'вымогать': 'sense:extort',
            'домогаться': 'sense:seek',
            'мощи': 'sense:relic',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertTrue(_has_sense(lemma, root))

    def test_white_squirrel_and_protein_words_stay_separate(self):
        expected = {
            'белый': 'sense:white',
            'белка': 'sense:squirrel',
            'белок': 'sense:protein',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertTrue(_has_sense(lemma, root))

    def test_know_and_nobility_readings_of_znat_are_separate(self):
        # The collective noun reads as знать² (homonym_lemmas.tsv).
        self.assertEqual(_sense_set('знать'), {'sense:know'})
        self.assertEqual(_sense_set('знать²'), {'sense:nobility'})
        self.assertTrue(_has_sense('знатность', 'sense:nobility'))
        self.assertEqual(_sense_set('знатный'), {'sense:nobility'})

    def test_knowing_words_split_by_modern_meaning(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for guess, target, expected in (
            ('сознание', 'осознать', True),
            ('познание', 'познавательный', True),
            ('узнать', 'опознать', True),
            ('узнать', 'разузнать', True),
            ('успеть', 'успевающий', True),
            ('преуспеть', 'успех', True),
            ('подоспеть', 'успеть', True),
            ('знать', 'познание', False),
            ('сознание', 'признание', False),
            ('успешный', 'успевать', False),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertEqual(bool(MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(target))), expected)

    def test_further_and_nickname_split_from_distance_and_naming(self):
        def gameplay_opens(guess, text):
            return bool(matching_lemmas(tokenize_text(text), guess))

        for guess, text, expected in (
            ('даль', 'далее', False), ('даль', 'Пойдём дальше.', False),
            ('далеко', 'Пойдём дальше.', False), ('дальше', 'далеко', False),
            ('дальше', 'далее', True), ('далее', 'Пойдём дальше.', True),
            ('далее', 'дальнейшем', True), ('даль', 'далекий', True),
            ('прозвище', 'названием', False), ('прозвище', 'прозвать', True),
            ('назвать', 'название', True),
        ):
            with self.subTest(guess=guess, text=text):
                self.assertEqual(gameplay_opens(guess, text), expected)

    def test_vomiting_splits_from_tearing(self):
        # Complaint 374: «рвота» opened «подорвать» through sense:rip.
        for guess, target, expected in (
            ('рвота', 'подорвать', False), ('рвота', 'взрыв', False),
            ('рвотный', 'рвота', True), ('рвотное', 'рвота', True),
            ('противорвотный', 'рвота', True), ('рвать', 'подорвать', True),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertEqual(bool(opens(guess, target)), expected)

    def test_write_and_urinate_readings_of_pisat_are_separate(self):
        for lemma in ('писать', 'писаться'):
            with self.subTest(lemma=lemma):
                self.assertTrue({'sense:review_writing', 'sense:urinate'} <= _sense_set(lemma))

    def test_light_and_society_readings_of_svet_are_separate(self):
        self.assertTrue(_has_sense('свет', 'sense:light'))
        self.assertTrue(_has_sense('светский', 'sense:society'))
        self.assertTrue(_has_sense('светить', 'sense:light'))

    def test_calling_and_designation_words_are_separate(self):
        self.assertTrue(_has_sense('звать', 'sense:review_calling'))
        self.assertTrue(_has_sense('название', 'sense:review_designation'))
        # Звание is a rank: it opened «призывает» in Мёртвые души (2026-12-11).
        self.assertTrue(_has_sense('звание', 'sense:review_title'))
        self.assertNotIn('sense:review_calling', _sense_set('звание'))

    def test_chin_family_meanings_are_separate(self):
        expected = {
            'починка': 'sense:review_repair',
            'причина': 'sense:review_cause',
            'сочинение': 'sense:review_compose',
            'вчиняться': 'sense:review_legal_filing',
            'подчинение': 'sense:review_rank_order',
            'чинный': 'sense:review_rank_order',
            'бесчинство': 'sense:review_disorder',
            'начинка': 'sense:review_stuff',
            'начало': 'sense:begin_start',
            'начальник': 'sense:authority',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertTrue(_has_sense(lemma, root))
        self.assertTrue(set(structures_of('свет')).isdisjoint(structures_of('светский')))

    def test_counting_reading_and_honor_senses_are_separate(self):
        self.assertTrue(set(structures_of('счет')).isdisjoint(structures_of('читать')))
        self.assertTrue(set(structures_of('расчет')).isdisjoint(structures_of('чтение')))
        self.assertTrue(set(structures_of('почет')).isdisjoint(structures_of('читать')))
        # считать counts (подсчитать, пересчитать); reading off is считывать,
        # so считать no longer opens читатель.
        self.assertTrue(_has_sense('считать', 'sense:count'))
        self.assertNotIn(('root:read',), structures_of('считать'))
        self.assertTrue(_has_sense('подсчитать', 'sense:count'))
        self.assertTrue(_has_sense('почитать', 'sense:honor'))
        self.assertIn(('root:read',), structures_of('почитать'))

    def test_kosa_homonyms_keep_separate_readings(self):
        self.assertTrue({'sense:scythe', 'sense:hair_braid', 'sense:spit_landform'} <= _sense_set('коса'))
        self.assertTrue({'sense:scythe', 'sense:oblique'} <= _sense_set('косить'))
        self.assertTrue(set(structures_of('косарь')).isdisjoint(structures_of('косичка')))
        self.assertTrue(set(structures_of('косой')).isdisjoint(structures_of('косичка')))

POSITIVES = (
    ('вскоре', 'скорость'),
    ('мёд', 'медовый'),
    ('день', 'дневной'),
    ('большой', 'больший'),
    ('пчела', 'пчелиный'),
    ('бежать', 'бег'),
    ('конец', 'кончать'),
    ('нога', 'ножка'),
    ('пять', 'пятый'),
    ('новый', 'новизна'),
)

NEGATIVES = (
    ('воздух', 'дышать'),
    ('достаточный', 'состав'),
    ('достаточный', 'становиться'),
    ('достаточный', 'представлять'),
    ('достаточный', 'остаться'),
    ('необходимый', 'выходить'),
    ('образ', 'раз'),
    ('образ', 'сразу'),
    ('цвет', 'цветковый'),
    ('цвет', 'цветок'),
    ('цвет', 'цветение'),
    ('цвет', 'цветник'),
    ('один', 'однако'),
    ('один', 'одинаковый'),
    ('личинка', 'отличие'),
    ('строить', 'три'),
    ('верхний', 'совершать'),
    ('верхний', 'верхнечелюстной'),
    ('печка', 'обеспечить'),
    ('брачный', 'забраться'),
    ('самый', 'самец'),
    ('самый', 'самка'),
    ('слово', 'условие'),
    ('год', 'погода'),
    ('запас', 'опасность'),
    ('равный', 'уровень'),
    ('друг', 'другой'),
    ('полукольцо', 'поляризовать'),
    ('вода', 'водить'),
    ('вода', 'пчеловод'),
    ('лето', 'лететь'),
    ('семь', 'семья'),
    ('полный', 'половина'),
    ('полный', 'полноценный'),
    ('соты', 'сотня'),
    ('белый', 'белок'),
    ('белый', 'белка'),
    ('белый', 'белковый'),
    ('вместе', 'местность'),
    ('вместе', 'вместо'),
    ('вместе', 'вместить'),
    ('общий', 'общественный'),
    ('сложный', 'складывать'),
    ('сложный', 'складываться'),
    ('вывести', 'возводить'),
    ('вывести', 'разводить'),
    ('жилка', 'сухожилие'),
    ('ценность', 'полноценный'),
    ('следовательно', 'следовать'),
    ('прибыль', 'быть'),
    ('прибыть', 'быть'),
    ('прибыли', 'быть'),
    ('сыр', 'сырость'),
    ('год', 'годный'),
    ('гора', 'горний'),
    ('среда', 'средний'),
    ('свет', 'светский'),
    ('свод', 'сводник'),
    ('мель', 'мельник'),
    ('колос', 'колосник'),
    ('плот', 'плотник'),
    ('погреб', 'погребение'),
    ('устав', 'уставание'),
    ('удар', 'ударение'),
    ('лебеда', 'лебединый'),
    ('мара', 'маревый'),
    ('страна', 'странный'),
    ('суд', 'судный'),
    ('краса', 'красный'),
    ('крупа', 'крупный'),
    ('плоть', 'плотный'),
    ('чета', 'четный'),
    ('душный', 'душа'),
    ('червовый', 'червь'),
)


class LexicalResolverTests(SimpleTestCase):
    def test_reviewed_organization_and_university_pairs_open_in_gameplay(self):
        pairs = (
            ('Гарвард', 'гарвардский'), ('Кембридж', 'кембриджский'),
            ('Оксфорд', 'оксфордский'), ('Принстон', 'принстонский'),
            ('Стэнфорд', 'стэнфордский'), ('Корнелл', 'корнеллский'),
            ('Дартмут', 'дартмутский'), ('Интерпол', 'интерполовский'),
            ('НАТО', 'натовский'), ('Коминтерн', 'коминтерновский'),
            ('НАСА', 'насовский'), ('Евросоюз', 'евросоюзовский'),
            ('ЖЭК', 'жэковский'), ('ВОЗ', 'возовский'),
        )
        for name, adjective in pairs:
            with self.subTest(name=name, adjective=adjective):
                self.assertIn(adjective, matching_lemmas(tokenize_text(adjective), name))
                self.assertTrue(matching_lemmas(tokenize_text(name), adjective))

    def test_granata_complaints_open_barrel_rifle_and_battle_words(self):
        for guess, target in (
            ('ствол', 'подствольных'), ('ствол', 'стволик'),
            ('винтовка', 'винтовочных'), ('винтовка', 'винтовой'),
            ('бой', 'боевой'), ('бой', 'боец'), ('бой', 'битва'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(matching_lemmas(tokenize_text(target), guess))

    def test_battle_noun_does_not_open_hitting_words(self):
        for target in ('бить', 'обои', 'обойный', 'прибойный', 'бесперебойный', 'бойкий'):
            with self.subTest(target=target):
                self.assertFalse(matching_lemmas(tokenize_text(target), 'бой'))
        self.assertTrue(matching_lemmas(tokenize_text('прибойный'), 'прибой'))

    def test_who_acronym_does_not_link_common_noun_voz(self):
        for common_noun in ('воз', 'воза', 'возы'):
            with self.subTest(common_noun=common_noun):
                self.assertNotIn('возовский', matching_lemmas(tokenize_text('возовский'), common_noun))
                self.assertFalse(matching_lemmas(tokenize_text(common_noun), 'возовский'))

    def test_yale_name_opens_adjective_in_gameplay(self):
        for guess, target, expected in (
            ('Йель', 'Йельский', 'йельский'),
            ('Йель', 'Йельского', 'йельский'),
            ('Йельский', 'Йель', 'йель'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertIn(expected, matching_lemmas(tokenize_text(target), guess))

    def test_confirmed_censorly_word_match_reports_from_last_day(self):
        """Keep the latest confirmed production reports reproducible locally."""
        expected_open = (
            ('математика', 'Математический'),
            ('это', 'эти'),
            ('ион', 'ионно'),
            ('вещь', 'вещевой'),
            ('вещество', 'вещественный'),
            ('свой', 'свойский'),
            ('присваивание', 'присвоить'),
            ('рассуждение', 'рассуждать'),
            ('ссуда', 'ссужать'),
            ('гниют', 'гнилой'),
            ('шествие', 'шествовать'),
            ('сосуд', 'сосудистый'),
            ('вес', 'весомый'),
            ('способный', 'способность'),
            ('светящийся', 'светило'),
            ('победа', 'побеждать'),
            ('округ', 'окружной'),
            ('окружать', 'окружающими'),
            ('круг', 'круглый'),
            ('целей', 'прицельный'),
            ('целее', 'цельного'),
            ('правило', 'неправильно'),
            ('править', 'исправлять'),
            ('правительство', 'межправительственный'),
            ('управление', 'управленец'),
            ('правый', 'ультраправый'),
            ('правый', 'правша'),
            ('правый', 'правота'),
            ('неправый', 'правда'),
            ('оправиться', 'поправился'),
            ('поправка', 'поправился'),
            ('справиться', 'справка'),
            ('оправа', 'оправить'),
        )
        expected_closed = (
            ('жалование', 'жалевшая'),
            ('требовать', 'употребления'),
            ('связано', 'вяжущих'),
            ('электрон', 'электрическое'),
            ('третий', 'Трои'),
            ('имя', 'им'),
            ('три', 'Трои'),
            ('вещи', 'веществ'),
            ('свойство', 'своими'),
            ('суд', 'рассуждения'),
            ('суд', 'ссуда'),
            ('суд', 'пересуды'),
            ('свой', 'свояк'),
            ('свой', 'присвоение'),
            ('гниют', 'отгоняет'),
            ('нашествием', 'прошедший'),
            ('сосудистая', 'посуда'),
            ('взвесь', 'перевешивает'),
            ('способы', 'приспособление'),
            ('светящийся', 'светлее'),
            ('бедный', 'побеждать'),
            ('округа', 'окружающими'),
            ('целей', 'цельного'),
            ('целей', 'целостность'),
            ('править', 'неправильно'),
            ('ультраправый', 'антиправительственный'),
            ('неправый', 'справа'),
            ('справка', 'справить'),
            ('оправа', 'оправиться'),
            ('вправить', 'оправа'),
            # Audit 2026-12-29 (Коррупция): правый left the truth sense, so
            # правда no longer opens «прав» (право or the short правый).
            ('правда', 'прав'),
        )
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in expected_open:
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in expected_closed:
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_troy_forms_stay_with_troy_not_three(self):
        """Troy's case forms are not the homographic three/троить family."""
        troy_forms = ('Троя', 'Трои', 'Трою', 'Троей', 'Троею')
        troy_adjectives = ('троянский', 'троянская', 'троянское', 'троянские', 'троянского')

        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for left in troy_forms + troy_adjectives:
            for right in troy_forms + troy_adjectives:
                with self.subTest(expected='OPEN', guess=left, target=right):
                    self.assertTrue(gameplay_opens(left, right))
                    self.assertTrue(gameplay_opens(right, left))
            for right in ('три', '3', 'троить'):
                with self.subTest(expected='CLOSED', guess=left, target=right):
                    self.assertFalse(gameplay_opens(left, right))
                    self.assertFalse(gameplay_opens(right, left))

    def test_tian_shan_forms_open_each_other_not_names(self):
        """Тянь-Шане/-Шанем/-Шаня are the mountains, not the names Шана/Шаня."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess in ('Шань', 'шань', 'Шане', 'Тянь-Шань', 'тянь-шаньский'):
            for target in ('на Тянь-Шане', 'Тянь-Шанем', 'Тянь-Шаня', 'Тянь-Шаню'):
                with self.subTest(expected='OPEN', guess=guess, target=target):
                    self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('Шана', 'на Тянь-Шане'), ('шаньга', 'на Тянь-Шане'), ('Шань', 'шаньга'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_sel_family_splits_settling_by_prefix_meaning(self):
        """Поселение, население, выселение and переселение are different acts."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('население', 'населенный'), ('население', 'перенаселение'),
            ('поселение', 'поселиться'), ('селиться', 'поселенец'),
            ('переселенец', 'переселение'), ('выселить', 'отселить'),
            ('вселиться', 'заселение'), ('расселение', 'расселить'),
            ('село', 'сельский'), ('вселенная', 'вселенский'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('поселения', 'Население'), ('поселение', 'переселение'),
            ('выселение', 'вселение'), ('заселить', 'население'),
            ('расселение', 'поселение'), ('село', 'поселение'),
            ('вселенная', 'вселение'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_kol_family_splits_ring_wheel_and_around(self):
        """Коло gave ring, wheel and «around» words that players do not link."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        # «ок.» in Wikipedia dates is read as около.
        tokens = [{'kind': 'content', 'surface': 'ок', 'lemma': 'около'}]
        self.assertEqual(matching_lemmas(tokens, 'кольцо'), set())
        for guess, target in (
            ('кольцо', 'кольчуга'), ('колечко', 'кольцевой'), ('кольцо', 'окольцевать'),
            ('колесо', 'колея'), ('колесо', 'коляска'), ('поколесить', 'колесо'),
            ('околица', 'окольный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('кольцо', 'около'), ('кольцо', 'колесо'), ('колесо', 'окольный'),
            ('околица', 'кольцо'), ('околесица', 'околица'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_russian_language_label_guess_opens_russian_only_beside_the_label(self):
        # «рус» is also русый: like «нем», it reads as русский only where the
        # article uses the label.
        tokens = [{'kind': 'content', 'surface': 'русский', 'lemma': 'русский'}]
        self.assertEqual(matching_lemmas(tokens, 'рус'), set())
        labelled = tokenize_text('Москва (рус. Москва). Русский язык.')
        self.assertIn('русский', matching_lemmas(labelled, 'рус'))

    def test_guess_prefers_citation_reading_over_inflected_homonym(self):
        tokens = [
            {'kind': 'content', 'surface': 'усталый', 'lemma': 'усталый'},
            {'kind': 'content', 'surface': 'устав', 'lemma': 'устав'},
            {'kind': 'content', 'surface': 'испарять', 'lemma': 'испарять'},
            {'kind': 'content', 'surface': 'пара', 'lemma': 'пара'},
            {'kind': 'content', 'surface': 'быть', 'lemma': 'быть'},
            {'kind': 'content', 'surface': 'суть', 'lemma': 'суть'},
        ]

        self.assertNotIn('усталый', matching_lemmas(tokens, 'устав'))
        self.assertIn('устав', matching_lemmas(tokens, 'устав'))
        self.assertNotIn('испарять', matching_lemmas(tokens, 'пара'))
        self.assertIn('пара', matching_lemmas(tokens, 'пара'))
        self.assertNotIn('быть', matching_lemmas(tokens, 'суть'))

    def test_guess_without_citation_form_keeps_all_live_readings(self):
        tokens = [
            {'kind': 'content', 'surface': 'прибыть', 'lemma': 'прибыть'},
            {'kind': 'content', 'surface': 'прибыль', 'lemma': 'прибыль'},
        ]
        hits = matching_lemmas(tokens, 'прибыли')
        self.assertIn('прибыть', hits)
        self.assertIn('прибыль', hits)

    def test_reviewed_missing_root_assignments_use_gameplay_matcher(self):
        tokens = [
            {'kind': 'content', 'surface': 'сенатор', 'lemma': 'сенатор'},
            {'kind': 'content', 'surface': 'сенатский', 'lemma': 'сенатский'},
            {'kind': 'content', 'surface': 'иволговые', 'lemma': 'иволговый'},
        ]
        self.assertEqual(
            matching_lemmas(tokens, 'сенат'),
            {'сенатор', 'сенатский'},
        )
        self.assertEqual(matching_lemmas(tokens, 'иволга'), {'иволговый'})

    def test_reviewed_opaque_and_alternating_roots_open_in_gameplay(self):
        tokens = [
            {'kind': 'content', 'surface': 'империя', 'lemma': 'империя'},
            {'kind': 'content', 'surface': 'император', 'lemma': 'император'},
            {'kind': 'content', 'surface': 'Наполеон', 'lemma': 'наполеон'},
            {'kind': 'content', 'surface': 'Наполеоновский', 'lemma': 'наполеоновский'},
            {'kind': 'content', 'surface': 'кораллы', 'lemma': 'коралл'},
            {'kind': 'content', 'surface': 'коралловый', 'lemma': 'коралловый'},
        ]
        self.assertIn('император', matching_lemmas(tokens, 'империя'))
        self.assertIn('империя', matching_lemmas(tokens, 'император'))
        self.assertIn('наполеоновский', matching_lemmas(tokens, 'Наполеон'))
        self.assertIn('наполеон', matching_lemmas(tokens, 'Наполеоновский'))
        self.assertIn('коралловый', matching_lemmas(tokens, 'коралл'))
        self.assertIn('коралл', matching_lemmas(tokens, 'коралловых'))

    def test_garnet_family_opens_adjectives_but_not_grenade_launcher(self):
        tokens = [
            {'kind': 'content', 'surface': 'гранату', 'lemma': 'граната'},
            {'kind': 'content', 'surface': 'гранатовый', 'lemma': 'гранатовый'},
            {'kind': 'content', 'surface': 'гранатный', 'lemma': 'гранатный'},
            {'kind': 'content', 'surface': 'гранатомёт', 'lemma': 'гранатомет'},
        ]
        opened = {'граната', 'гранатовый', 'гранатный'}
        self.assertEqual(matching_lemmas(tokens, 'Граната'), opened)
        self.assertEqual(matching_lemmas(tokens, 'гранат'), opened)
        self.assertEqual(matching_lemmas(tokens, 'гранатовым'), opened)
        self.assertEqual(matching_lemmas(tokens, 'гранатомёт'), {'гранатомет'})

    def test_reviewed_opaque_sky_adjectives_open_from_their_nouns(self):
        tokens = [
            {'kind': 'content', 'surface': 'тюркского', 'lemma': 'тюркский'},
            {'kind': 'content', 'surface': 'татарского', 'lemma': 'татарский'},
            {'kind': 'content', 'surface': 'офицерский', 'lemma': 'офицерский'},
            {'kind': 'content', 'surface': 'казахской', 'lemma': 'казахский'},
        ]
        self.assertIn('тюркский', matching_lemmas(tokens, 'тюрк'))
        self.assertIn('тюркский', matching_lemmas(tokens, 'тюрки'))
        self.assertIn('татарский', matching_lemmas(tokens, 'татарин'))
        self.assertIn('офицерский', matching_lemmas(tokens, 'офицер'))
        self.assertIn('казахский', matching_lemmas(tokens, 'казах'))

    def test_reviewed_nest_anchors_open_the_anchor_family(self):
        tokens = [
            {'kind': 'content', 'surface': 'обычно', 'lemma': 'обычно'},
            {'kind': 'content', 'surface': 'часто', 'lemma': 'часто'},
            {'kind': 'content', 'surface': 'вид', 'lemma': 'вид'},
            {'kind': 'content', 'surface': 'исторически', 'lemma': 'исторически'},
            {'kind': 'content', 'surface': 'неверно', 'lemma': 'неверно'},
            {'kind': 'content', 'surface': 'вероятность', 'lemma': 'вероятность'},
            {'kind': 'content', 'surface': 'треугольник', 'lemma': 'треугольник'},
        ]
        self.assertIn('обычно', matching_lemmas(tokens, 'обыкновенный'))
        self.assertIn('часто', matching_lemmas(tokens, 'частота'))
        self.assertIn('вид', matching_lemmas(tokens, 'подвид'))
        self.assertIn('исторически', matching_lemmas(tokens, 'историк'))
        self.assertIn('неверно', matching_lemmas(tokens, 'неверный'))
        self.assertIn('вероятность', matching_lemmas(tokens, 'невероятный'))
        # Anchors copy one sense, and compounds are never anchored.
        self.assertNotIn('вид', matching_lemmas(tokens, 'видеть'))
        self.assertNotIn('часто', matching_lemmas(tokens, 'часть'))
        self.assertNotIn('вероятность', matching_lemmas(tokens, 'верить'))
        self.assertNotIn('треугольник', matching_lemmas(tokens, 'три'))

    def test_instrumental_adverbs_open_their_noun(self):
        # Bug #520: pymorphy's adverb «годами» is a citation form and hides the
        # noun reading год, and the adverb itself had no root.
        for lemma in ('годами', 'год'):
            tokens = [{'kind': 'content', 'surface': 'годами', 'lemma': lemma}]
            for guess in ('год', 'года', 'годы'):
                self.assertIn(lemma, matching_lemmas(tokens, guess), (lemma, guess))
        for guess, target in (
            ('место', 'местами'), ('день', 'днями'), ('сила', 'силой'),
            ('сторона', 'стороной'), ('случай', 'случаем'), ('дух', 'духом'),
        ):
            self.assertTrue(opens(guess, target), (guess, target))
        self.assertTrue(opens('местами', 'место'))

    def test_corpus_batch_a1_families(self):
        tokens = [
            {'kind': 'content', 'surface': 'компании', 'lemma': 'компания'},
            {'kind': 'content', 'surface': 'организации', 'lemma': 'организация'},
            {'kind': 'content', 'surface': 'стилистика', 'lemma': 'стилистика'},
            {'kind': 'content', 'surface': 'министерство', 'lemma': 'министерство'},
            {'kind': 'content', 'surface': 'детерминироваться', 'lemma': 'детерминироваться'},
            {'kind': 'content', 'surface': 'тематика', 'lemma': 'тематика'},
        ]
        self.assertIn('компания', matching_lemmas(tokens, 'авиакомпания') | matching_lemmas(tokens, 'компания'))
        self.assertIn('организация', matching_lemmas(tokens, 'организовать'))
        self.assertIn('стилистика', matching_lemmas(tokens, 'стиль'))
        self.assertIn('министерство', matching_lemmas(tokens, 'министр'))
        self.assertIn('детерминироваться', matching_lemmas(tokens, 'детерминизм'))
        self.assertIn('тематика', matching_lemmas(tokens, 'тема'))
        # Separate roots for diverging senses and spelling-only coincidences.
        self.assertNotIn('организация', matching_lemmas(tokens, 'организм'))
        self.assertNotIn('стилистика', matching_lemmas(tokens, 'стол'))
        self.assertNotIn('детерминироваться', matching_lemmas(tokens, 'термин'))
        self.assertNotIn('тематика', matching_lemmas(tokens, 'темный'))

    def test_corpus_batch_a2_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('работа', 'рабочий'), ('поэт', 'поэма'),
            ('датировка', 'дата'), ('организм', 'органический'), ('революция', 'революционный'),
            ('редакция', 'редактор'), ('клавиша', 'клавиатура'), ('минимум', 'минимальный'),
            ('генерал', 'генеральский'), ('генеральный', 'генерализация'), ('граф', 'графиня'),
            ('карьера', 'карьерист'), ('вулкан', 'вулканический'), ('идея', 'идейный'),
            ('корона', 'коронация'), ('уничтожить', 'уничтожение'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # Rejected Tikhonov roots keep their diverging senses apart.
        for guess, target in (
            ('дата', 'датский'), ('генерал', 'генеральный'), ('график', 'граф'),
            ('чайхана', 'хан'), ('эра', 'эрэс'), ('диалект', 'диалектика'),
            ('вулкан', 'вулканизация'), ('идея', 'идеал'), ('персонаж', 'персонал'),
            ('диск', 'дискотека'), ('трон', 'позитрон'), ('номинация', 'номинатив'),
            # International is its own sense (complaint 462).
            ('народ', 'международный'), ('народами', 'Международной'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_corpus_batch_a3_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('мода', 'модный'), ('нацизм', 'нацистский'), ('мобильный', 'мобильность'),
            ('библия', 'библейский'), ('атеизм', 'теизм'), ('диктатура', 'диктатор'),
            ('идеал', 'идеальный'), ('вирус', 'вирусный'), ('турок', 'турецкий'),
            ('реакция', 'реагировать'), ('регулярный', 'иррегулярный'),
            ('регулировать', 'урегулирование'), ('промежуток', 'промежуточный'),
            ('сегодня', 'сегодняшний'), ('терапия', 'терапевт'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('мода', 'модификация'), ('мобильный', 'автомобиль'), ('библия', 'библиотека'),
            ('ода', 'электрод'), ('диктатура', 'диктовать'), ('идея', 'идеал'),
            ('регулировать', 'иррегулярный'), ('атлас', 'атласный'),
            # Nazism keeps its own root: нация opens neither way.
            ('нация', 'нацист'), ('нация', 'нацизм'), ('нацист', 'национальный'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_corpus_batch_a4_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('полиция', 'полицейский'), ('симфония', 'симфонический'), ('модель', 'моделирование'),
            ('католический', 'католик'), ('этика', 'этический'), ('диагноз', 'диагностика'),
            ('касса', 'кассир'), ('экспорт', 'импорт'), ('оптимизация', 'оптимальный'),
            ('соло', 'солист'), ('действие', 'задействовать'), ('коллектив', 'коллективный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('этика', 'этикет'), ('хроника', 'хронический'), ('хроника', 'синхронный'),
            ('касса', 'кассация'), ('таксон', 'такси'), ('плантация', 'трансплантация'),
            ('швейцарец', 'швейцар'), ('тайский', 'тайна'), ('экспорт', 'порт'),
            ('мода', 'модификация'), ('ликвидация', 'ликвидный'), ('оптимальный', 'оптимизм'),
            ('персонал', 'персональный'), ('посольство', 'сольный'), ('демон', 'демонстрация'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_compound_batch_c1_families(self):
        """A reviewed compound opens its own family, never by one component."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('самолет', 'самолетный'), ('столетие', 'столетний'), ('треугольник', 'треугольный'),
            ('иностранный', 'иностранец'), ('взаимодействие', 'взаимодействовать'),
            ('законодательство', 'законодательный'), ('экология', 'экологический'),
            ('телевидение', 'телевизор'), ('фотография', 'фотограф'),
            ('автобиография', 'биография'), ('бомба', 'бомбардировщик'),
            # A reviewed compound head opens the compound (test_reviewed_compound_heads_open_the_compound).
            ('угол', 'треугольник'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('лет', 'самолет'), ('лето', 'столетие'),
            ('прямоугольный', 'треугольник'), ('страна', 'иностранный'),
            ('действие', 'взаимодействие'), ('закон', 'законодательство'),
            ('логика', 'экология'), ('телевидение', 'телефон'), ('граф', 'фотография'),
            ('паровоз', 'пароход'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_compound_batch_c2_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('ежегодный', 'ежегодник'), ('взаимосвязь', 'взаимосвязанный'), ('доброволец', 'добровольный'),
            ('космос', 'космонавт'), ('телеграф', 'телеграмма'), ('самоубийство', 'самоубийца'),
            ('основоположник', 'основополагающий'), ('демократия', 'демократизация'),
            ('археолог', 'археология'), ('статуя', 'статуэтка'),
            # A reviewed compound head opens the compound (test_reviewed_compound_heads_open_the_compound).
            ('год', 'ежегодный'), ('театр', 'кинотеатр'), ('убийство', 'самоубийство'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('ежегодный', 'ежедневный'), ('связь', 'взаимосвязь'),
            ('кино', 'кинотеатр'),
            ('вода', 'водопровод'), ('трубопровод', 'водотрубный'), ('правосудие', 'суд'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_compound_batch_c3_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('чесотка', 'чесоточный'), ('поликлиника', 'клиника'), ('дружелюбный', 'недружелюбный'),
            ('трудоспособный', 'нетрудоспособный'), ('стереотип', 'стереотипный'),
            ('старообрядец', 'старообрядческий'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('носорог', 'рогоносец'), ('нос', 'носорог'), ('друг', 'дружелюбный'),
            ('кровотечение', 'течение'), ('единорог', 'рог'), ('налогообложение', 'налог'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_proper_batch_p1_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('византия', 'византийский'), ('голландия', 'голландский'), ('швейцарец', 'швейцария'),
            ('литва', 'литовский'), ('персия', 'персидский'), ('греция', 'греческий'),
            ('кельн', 'кельнский'), ('нобель', 'нобелевский'), ('турок', 'турция'),
            ('австралиец', 'австралия'), ('греча', 'гречка'), ('грек', 'греческий'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # Common nouns that look like demonyms stay out of the families.
        for guess, target in (
            ('швейцар', 'швейцария'), ('персик', 'персидский'), ('греча', 'греческий'),
            ('греческий', 'гречиха'), ('пиво', 'пермский'),
            ('шотландия', 'шотландка'), ('чехия', 'чешка'), ('венгрия', 'венгерка'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_rejected_spelling_fallback_batch_e1(self):
        """A unique spelling match is a guess; reviewed wrong guesses stay closed."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('ком', 'комедия'), ('венок', 'вена'), ('положить', 'логика'), ('турить', 'турист'),
            ('оптовый', 'оптика'), ('культя', 'культ'), ('колонна', 'колонизация'), ('расти', 'раса'),
            ('трогать', 'трагедия'), ('хромать', 'хром'), ('юркий', 'юрист'), ('корточки', 'корт'),
            ('милый', 'миля'), ('жесть', 'жест'), ('армия', 'армянин'), ('дно', 'дон'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('комедия', 'комедийный'), ('логика', 'логический'), ('турист', 'туризм'),
            ('колония', 'колонизация'), ('раса', 'расизм'), ('жест', 'жестовый'),
            ('армения', 'армянин'), ('дон', 'донской'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_rejected_spelling_fallback_batch_e2(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('сон', 'диссонанс'), ('уют', 'ют'), ('сопеть', 'сапер'), ('тут', 'тутовник'),
            ('руно', 'рунический'), ('гам', 'экзогамия'), ('спорить', 'спора'),
            ('болтать', 'прибалтийский'), ('рвать', 'нарвал'), ('герб', 'гербарий'),
            ('куб', 'кубок'), ('кубок', 'куб'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (('спора', 'микроспора'), ('балтийский', 'прибалтийский'), ('куб', 'кубик')):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_family_sense_splits_batch_f1(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('лицо', 'наличие'), ('лицо', 'личность'), ('лицо', 'улика'), ('лицо', 'приличный'),
            ('короткий', 'прекратить'), ('хор', 'хорь'), ('точка', 'сутки'),
            ('приказ', 'казаться'), ('позволять', 'продовольствие'), ('бредовый', 'бродить'),
            ('уровень', 'равный'), ('равный', 'уровень'), ('продолжать', 'долгий'), ('долгий', 'продолжение'),
            ('заговор', 'говорить'), ('говорить', 'заговор'), ('приговор', 'говорить'),
            ('зависимость', 'висеть'), ('висеть', 'зависеть'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('лицо', 'облик'), ('личный', 'личность'), ('наличие', 'наличный'),
            ('прекратить', 'прекращение'), ('короткий', 'сократить'), ('хор', 'хоровой'),
            ('указ', 'приказ'), ('бред', 'бредовый'), ('равный', 'уравнение'),
            ('продолжать', 'продолжение'), ('долгий', 'надолго'), ('говорить', 'разговор'),
            ('приговор', 'приговорить'), ('зависимость', 'независимость'), ('висеть', 'свисать'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_sense_splits_from_granata_complaints(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        # Распространение is spreading, not space. Назначение also names a
        # purpose (назначение прибора), so it opens предназначенный.
        for guess, target in (
            ('распространение', 'пространстве'), ('пространство', 'распространение'),
            ('назначить', 'предназначенные'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('Назначение', 'предназначенные'), ('предназначение', 'назначение'),
            ('назначение', 'назначить'), ('распространить', 'распространение'),
            ('пространство', 'пространственный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_osob_individual_being_is_apart_from_peculiarity(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('особенность', 'особи'), ('особый', 'особь'), ('особь', 'особенный'),
            ('обособленный', 'особа'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('особь', 'особи'), ('особа', 'особь'), ('особый', 'особенность'),
            ('обособить', 'особый'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_orphan_batch_f5_words_open_their_relatives(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('нахождение', 'находиться'), ('дальнейший', 'далее'),
            ('способный', 'способ'), ('расположение', 'располагаться'),
            ('удача', 'неудачный'), ('принять', 'прием'),
            ('предположение', 'предполагать'), ('замужество', 'муж'), ('питание', 'питаться'),
            ('выход', 'выходец'),
            ('вдохновение', 'вдохновить'), ('архитектура', 'архитектурный'),
            ('социализм', 'социальный'), ('мелодия', 'мелодичный'), ('нитка', 'нить'),
            ('артиллерия', 'артиллерийский'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_reviewed_row_audit_r1_spin_is_not_the_back(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        # «спина» itself is also the genitive of спин; «спиной» is only the back.
        self.assertFalse(gameplay_opens('спиновый', 'спиной'))
        self.assertTrue(gameplay_opens('спин', 'спиновый'))
        self.assertTrue(gameplay_opens('спина', 'спинной'))

    def test_nest_anchor_audit_n1_false_openings(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('яростный', 'ярко'), ('непрерывный', 'взрыв'), ('подрывать', 'непрерывный'),
            ('беспутство', 'путешествие'), ('ничтожный', 'ничья'), ('легко', 'льгота'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('ярость', 'яростный'), ('прервать', 'непрерывный'), ('перерыв', 'прерывать'),
            ('взрыв', 'взрывной'), ('распутство', 'беспутный'), ('ничто', 'ничтожный'),
            ('льгота', 'льготный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_opaque_audit_o1_draconian_is_not_dragon(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        self.assertFalse(gameplay_opens('драконовский', 'дракон'))
        self.assertFalse(gameplay_opens('дракон', 'драконовский'))
        self.assertTrue(gameplay_opens('драконовски', 'драконовский'))

    def test_kuznetsova_audit_k1_doubt_is_not_memory_or_opinion(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        self.assertFalse(gameplay_opens('сомневаться', 'упоминаться'))
        self.assertTrue(gameplay_opens('сомнение', 'сомневаться'))
        # Relabelled 2026-12-09 (complaint #419): doubt is its own sense.
        self.assertFalse(gameplay_opens('мнение', 'сомнительный'))
        # Relabelled 2026-12-10 (complaint #448): a mention is its own sense.
        self.assertFalse(gameplay_opens('помнить', 'упоминание'))
        self.assertTrue(gameplay_opens('помнить', 'напоминание'))

    def test_fallback_audit_e3_false_openings(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('остистый', 'ост'), ('ость', 'ост'), ('пластиковый', 'протопласт'),
            ('костерить', 'костер'), ('подклепанный', 'поклеп'), ('склеп', 'клепать'),
            ('запорошиться', 'порох'), ('танкер', 'танковый'), ('залягать', 'лягушка'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('ость', 'остистый'), ('клепать', 'заклепка'), ('порошок', 'пороша'),
            ('порох', 'пороховой'), ('танкер', 'танкерный'), ('лягать', 'залягать'),
            ('лягушка', 'лягушонок'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_latin_lookalikes_inside_a_cyrillic_word_fold_to_cyrillic(self):
        from games.puzzles.censorly.lexical.core import fold

        # Player report 2026-11-14: «Счëт» typed with Latin ë did not open «счётом».
        self.assertEqual(fold('Счëт'), 'счет')
        self.assertEqual(fold('Cтол'), 'стол')
        self.assertEqual(fold('pH-метр'), 'ph-метр')
        self.assertEqual(fold('IT-компания'), 'it-компания')
        self.assertEqual(fold('iPhone'), 'iphone')
        self.assertTrue(matching_lemmas(tokenize_text('счётом'), 'Счëт'))

    def test_batch_b7_wiktionary_only_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('шок', 'шокировать'), ('паника', 'панический'), ('йод', 'иод'),
            ('скептик', 'скептический'), ('впечатление', 'впечатлить'),
            ('реанимация', 'реанимационный'), ('абсурд', 'абсурдный'),
            ('ультрафиолет', 'ультрафиолетовый'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (('категория', 'категорический'), ('фонетика', 'фон')):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_batch_b6_wiktionary_relatives(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('индейский', 'индеец'), ('локализация', 'локальный'), ('позвоночник', 'позвонок'),
            ('хаотичный', 'хаос'), ('абстракция', 'абстрактный'), ('криминалист', 'криминальный'),
            ('логистический', 'логистика'), ('глобализация', 'глобальный'), ('бармен', 'бар'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('индейка', 'индеец'), ('звонок', 'позвоночник'), ('протектор', 'протекторат'),
            ('резидент', 'резиденция'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_orphan_batch_f7_second_readings(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('следствие', 'последствие'), ('последствие', 'следствие'), ('расследование', 'следствие'),
            ('казаться', 'показаться'), ('показать', 'показаться'), ('произойти', 'происшествие'),
            ('приблизительно', 'приближенно'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (('суд', 'судный'), ('шествие', 'происшествие')):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_correctness_sample_s4_false_openings(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('арматура', 'армия'), ('август', 'августейший'), ('августинец', 'август'),
            ('расплюснуться', 'плюс'), ('планеризм', 'план'), ('розничный', 'разный'),
            ('подпушка', 'опухоль'), ('опушать', 'опушка'), ('уволить', 'неволя'),
            # Relabelled 2026-12-09: позволить is permission, воля will.
            ('неволя', 'позволять'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('армировать', 'арматура'), ('плюсовать', 'плюс'), ('планер', 'планеризм'),
            ('запланировать', 'план'), ('розница', 'розничный'), ('неволя', 'невольничий'),
            ('опухнуть', 'опухоль'), ('пух', 'подпушка'),
            ('опушать', 'пушистый'), ('уволить', 'увольнение'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_batch_b5_lone_roots_open_their_derivatives(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('альбомный', 'альбом'), ('статусный', 'статус'), ('продюсерский', 'продюсер'),
            ('коррупционный', 'коррупция'), ('приоритетный', 'приоритет'), ('офисный', 'офис'),
            ('пародировать', 'пародия'), ('лотерейный', 'лотерея'), ('ренессансный', 'ренессанс'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('прессовый', 'пресса'), ('кардинальный', 'кардинал'), ('бюрократия', 'бюро'),
            ('таймер', 'тайм'), ('видеоклип', 'видео'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_reviewed_compound_heads_open_the_compound(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('сериал', 'телесериал'), ('мир', 'всемирный'), ('станция', 'радиостанция'),
            ('фестиваль', 'кинофестиваль'), ('театр', 'кинотеатр'), ('убийство', 'самоубийство'),
            ('время', 'одновременный'), ('этаж', 'двухэтажный'), ('система', 'экосистема'),
            ('день', 'ежедневный'), ('год', 'ежегодный'), ('неделя', 'еженедельник'),
            ('угол', 'треугольник'), ('измерение', 'трехмерный'), ('сторона', 'всесторонний'),
            ('стих', 'стихотворений'), ('стихи', 'стихотворный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            # Never the other way round.
            ('телесериал', 'сериал'), ('кинотеатр', 'кино'), ('самоубийство', 'убийство'),
            ('стихотворение', 'стих'),
            # The head's sense decides: годный is not год, дельный not неделя.
            ('годиться', 'ежегодный'), ('дельный', 'еженедельник'), ('образок', 'общеобразовательный'),
            ('часовня', 'многочасовой'), ('лето', 'многолетний'),
            # Compounds of two full roots have no reviewed head.
            ('земля', 'землетрясение'), ('лететь', 'самолет'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_orphan_batch_f6_words_open_their_relatives(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('происхождение', 'произошел'), ('происходит', 'произошло'),
            ('губернатор', 'губерния'), ('гипотетический', 'гипотеза'),
            ('никелевый', 'никель'), ('интеллигент', 'интеллигенция'), ('суверенитет', 'суверенный'),
            ('трактовать', 'трактовка'), ('династический', 'династия'),
            ('концептуальный', 'концепция'), ('рыцарский', 'рыцарь'), ('репрессивный', 'репрессия'),
            ('энциклопедический', 'энциклопедия'), ('гимназист', 'гимназия'),
            ('рецензент', 'рецензия'), ('аварийный', 'авария'), ('привилегированный', 'привилегия'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('резидент', 'резиденция'), ('консерватор', 'консерватория'),
            ('конвенция', 'конвент'), ('метрополитен', 'метрополия'), ('аудитор', 'аудитория'),
            ('кардинальный', 'кардинал'), ('симпатический', 'симпатия'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_corpus_batch_a6_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('вакцина', 'вакцинация'), ('эвакуация', 'эвакуировать'), ('гормон', 'гормональный'),
            ('консультант', 'консультация'), ('кавалерия', 'кавалерийский'), ('таблица', 'табличка'),
            ('серия', 'серийный'), ('центрифуга', 'центрифугирование'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('фуга', 'центрифуга'), ('рецепт', 'рецептор'), ('роман', 'романский'), ('титр', 'титрование'),
            ('криптон', 'криптография'), ('протекторат', 'протектор'), ('кавалергард', 'кавалерийский'),
            ('литий', 'палеолит'), ('дата', 'датский'), ('дискриминация', 'дискриминант'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_logy_compounds_keep_their_family_without_the_lay_root(self):
        """«-лог-» in технология is «наука о», not положить; the compound stays rooted."""
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('технология', 'технологический'), ('методология', 'методологический'),
            ('технологический', 'технологически'), ('логика', 'логический'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('логика', 'технология'), ('положить', 'технология'), ('техника', 'технология'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_correctness_sample_s1_bad_pairs_stay_closed(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('перекантовываться', 'кант'), ('гавана', 'гавань'), ('приткнутый', 'точка'),
            ('банковский', 'банка'), ('супруга', 'упругий'), ('петух', 'песня'),
            ('вплоть', 'плотность'), ('соткать', 'точка'), ('стык', 'точка'),
            ('столярный', 'столица'), ('стол', 'столица'), ('столица', 'стол'), ('розетка', 'роза'),
            ('насыпной', 'сопка'),
            ('степенной', 'постепенный'), ('непривычность', 'чрезвычайно'),
            # Relabelled 2026-12-08: точный is exactness, точка a point.
            ('точка', 'точный'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))
        for guess, target in (
            ('ткнуть', 'воткнуть'), ('соткать', 'выткать'),
            ('банк', 'банковский'), ('банка', 'баночка'), ('петух', 'петушок'),
            ('плотный', 'плотность'), ('столица', 'столичный'), ('стол', 'столяр'), ('роза', 'розовый'),
            ('сыпать', 'насыпь'), ('степень', 'степенной'), ('привычка', 'навык'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))

    def test_nest_anchor_batch_w4_2_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('чиновничество', 'чиновник'), ('свинина', 'свинья'), ('студент', 'студенческий'),
            ('медведь', 'медвежонок'), ('вино', 'винный'),
            ('век', 'увековечить'), ('тело', 'антитело'), ('москва', 'подмосковье'),
            ('тринадцать', 'тринадцатый'), ('мягкий', 'смягчить'), ('мягче', 'мягкость'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # Rejected nest-mates: different senses, homonyms and compounds.
        for guess, target in (
            ('вина', 'винный'), ('актер', 'актуальный'), ('текст', 'текстиль'),
            ('радиус', 'радиация'), ('лень', 'ленный'), ('гора', 'угорский'),
            ('идея', 'идеальный'), ('вид', 'видовой'), ('банк', 'банкомат'),
            ('три', 'тринадцатый'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_track_b_batch_1_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('блок', 'блокировать'), ('баланс', 'дисбаланс'), ('витамин', 'авитаминоз'),
            ('прогресс', 'прогрессивный'), ('интервью', 'интервьюер'), ('ферма', 'фермер'),
            ('мигрант', 'иммигрант'), ('выясниться', 'выяснить'), ('интенсивный', 'интенсивность'),
            ('нота', 'нотный'), ('такси', 'таксист'), ('интернет', 'интернетовский'),
            ('прогноз', 'спрогнозировать'), ('визит', 'визитка'), ('дойти', 'доходить'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # Rejected Tikhonov roots and look-alikes keep their senses apart.
        for guess, target in (
            ('нота', 'нотификация'), ('ферма', 'фермий'), ('такси', 'таксономия'),
            ('реакция', 'реактор'), ('блокнот', 'блок'), ('агрессия', 'прогресс'),
            ('призрак', 'приз'), ('склон', 'клон'), ('радиус', 'радио'),
            ('доход', 'доходить'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_track_d_batch_1_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        # Spellings shared with several game roots: own family or the right one.
        for guess, target in (
            ('изотоп', 'изотопный'), ('радон', 'радоновый'), ('кубик', 'кубический'),
            ('полюс', 'поляризация'), ('семантика', 'семантический'), ('копия', 'копировать'),
            ('сузить', 'сужаться'), ('плоский', 'уплощение'), ('частица', 'античастица'),
            ('уголь', 'углистый'), ('накопление', 'накопитель'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('топать', 'изотоп'), ('радость', 'радиация'), ('кубок', 'кубический'),
            ('поле', 'полярный'), ('семья', 'семантика'), ('копать', 'копировать'),
            ('легкий', 'легировать'), ('лавка', 'лава'), ('смерть', 'изомер'),
            ('курица', 'куратор'), ('тонкий', 'гипертония'), ('угол', 'углистый'),
            ('ведомый', 'неведомый'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_corpus_batch_a5_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('лингвист', 'лингвистика'), ('ремонт', 'отремонтировать'), ('патент', 'запатентовать'),
            ('трасса', 'трассировка'), ('координация', 'скоординировать'), ('ария', 'ариетта'),
            ('мобилизация', 'демобилизация'), ('агрессивный', 'агрессия'), ('коллега', 'коллегия'),
            ('живопись', 'живописец'), ('свинина', 'свиной'), ('верный', 'достоверный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # Mixed Tikhonov roots rejected in A5 keep their words apart.
        for guess, target in (
            ('ария', 'океанариум'), ('квартет', 'квартплата'), ('альт', 'альтиметр'),
            ('маг', 'универмаг'), ('магний', 'магнетрон'), ('мобилизация', 'автомобиль'),
            ('сага', 'саговник'), ('рацион', 'иррациональный'), ('тактика', 'тактичный'),
            ('фут', 'футбол'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_track_b_batch_2_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('метро', 'метрополитен'), ('токсичный', 'токсин'), ('фокус', 'сфокусировать'),
            ('партнер', 'партнерство'), ('реакция', 'реактивный'), ('мониторинг', 'монитор'),
            ('виртуальный', 'виртуальность'), ('мумия', 'мумификация'), ('храм', 'храмовый'),
            ('советский', 'постсоветский'), ('неоднозначный', 'однозначный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('бокс', 'боксит'), ('фокус', 'фокусник'), ('кавалер', 'кавалерия'),
            ('реакция', 'реактор'), ('секрет', 'секретарь'), ('медиа', 'медиатор'),
            ('метро', 'метр'), ('кафе', 'кафедра'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_compound_batch_c4_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('палеоген', 'палеогеновый'), ('чародей', 'чародейство'), ('психотерапия', 'психотерапевт'),
            ('тридцатилетний', 'тридцатилетие'), ('минералогия', 'минералогический'),
            ('защитник', 'полузащитник'), ('железобетон', 'железобетонный'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        # A compound opens only with its whole structure.
        for guess, target in (
            ('тридцатилетний', 'двадцатилетний'), ('лето', 'тридцатилетний'), ('логика', 'минералогия'),
            ('минерал', 'минералогия'), ('гость', 'гостеприимство'), ('воздух', 'воздухоплавание'),
            ('бетон', 'железобетон'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_track_b_batch_3_families(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('тверь', 'тверской'), ('палестина', 'палестинский'), ('псков', 'псковский'),
            ('блог', 'блогер'), ('гендер', 'гендерный'), ('конвекция', 'конвективный'),
            ('маркер', 'маркировка'), ('спровоцировать', 'провокация'), ('нейтрон', 'нейтрино'),
            ('проект', 'спроектировать'), ('виноделие', 'винодел'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('шум', 'шумер'), ('смола', 'смоленский'), ('хан', 'хань'), ('блок', 'блог'),
            ('марка', 'маркер'), ('свинья', 'свинг'), ('вино', 'виноделие'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_track_b_batch_4_substantivized_forms(self):
        def gameplay_opens(guess, target):
            return bool(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('основа', 'основное'), ('будущий', 'будущее'), ('глава', 'главное'),
            ('существование', 'существующий'), ('установка', 'установленный'),
            ('холод', 'холодное'), ('развитие', 'развивающийся'), ('спирт', 'спиртное'),
            ('сбор', 'сборная'), ('доклад', 'докладная'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(gameplay_opens(guess, target))
        for guess, target in (
            ('будить', 'будущее'), ('голова', 'главное'), ('сутки', 'существующий'),
            ('печать', 'впечатляющий'), ('мерить', 'умирающий'), ('производитель', 'производная'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(gameplay_opens(guess, target))

    def test_adverb_rule_opens_the_adjective_family(self):
        tokens = [
            {'kind': 'content', 'surface': 'примерно', 'lemma': 'примерно'},
            {'kind': 'content', 'surface': 'экономически', 'lemma': 'экономически'},
            {'kind': 'content', 'surface': 'по-русски', 'lemma': 'по-русски'},
            {'kind': 'content', 'surface': 'по-новому', 'lemma': 'по-новому'},
        ]
        self.assertIn('примерно', matching_lemmas(tokens, 'пример'))
        self.assertIn('экономически', matching_lemmas(tokens, 'экономика'))
        self.assertIn('по-русски', matching_lemmas(tokens, 'русский'))
        self.assertIn('по-новому', matching_lemmas(tokens, 'новость'))

    def test_adverb_rule_exceptions_are_not_generated(self):
        from games.puzzles.censorly.lexical.reviewed import ADVERB_BASES

        for adverb in ('совершенно', 'видимо', 'конечно', 'именно', 'довольно'):
            self.assertNotIn(adverb, ADVERB_BASES.data)

    def test_required_positives_are_symmetric(self):
        for left, right in POSITIVES:
            kind = explain(left, right)
            self.assertTrue(kind, f'{left}/{right} stayed closed')
            self.assertEqual(kind, explain(right, left))

    def test_required_negatives_stay_closed(self):
        for left, right in NEGATIVES:
            self.assertFalse(opens(left, right), f'{left}/{right} opened as {explain(left, right)}')
            self.assertFalse(opens(right, left))

    def test_old_graph_pairs_follow_the_reviewed_senses(self):
        # Pairs the retired proof graph judged differently. Reviewed sense
        # splits win: together ≠ place, pollination ≠ dust, клад ≠ лож.
        for left, right in (
            ('вместе', 'место'), ('опыление', 'пыль'), ('откладывать', 'отложить'),
            ('один', 'единственный'), ('пчела', 'пчеловод'), ('мёд', 'медоносный'),
            ('длина', 'длиться'),  # lasting in time ≠ length (Jev audit «Парус», 2026-12-17)
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')
        for left, right in (
            ('день', 'дневный'), ('строить', 'строительство'), ('длина', 'удлинить'),
            ('плав', 'плавание'), ('мир', 'мирской'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')

    def test_inflections_open_as_one_lexeme(self):
        for left, right in (
            ('улей', 'улья'), ('улей', 'ульями'), ('пчела', 'пчёлами'),
            ('прибыли', 'прибыть'), ('прибыли', 'прибыль'),
        ):
            self.assertEqual(explain(left, right), 'lexeme', f'{left}/{right}')
        self.assertFalse(opens('прибыли', 'быть'))

    def test_arbitrary_unicode_does_not_crash(self):
        surfaces = ('пчела', 'прибыли', 'строить', 'Apis', 'mellifera', 'DNA', 'α', 'Hox2', 'hello-world', 'mixed123')
        tokens = tokenize_text(' '.join(surfaces))
        for guess in surfaces:
            matching_lemmas(tokens, guess)
        self.assertEqual(matching_lemmas(tokenize_text('Apis apis пчела DNA'), 'Apis'), {lemma_of('Apis')})
        self.assertEqual(matching_lemmas(tokenize_text('пчела мёд'), 'фруктяка'), set())

    def test_article_wife_form_does_not_use_zhenya_reading(self):
        payload = build_puzzle_payload(
            wiki_title='Проверка',
            body_text='Евгений говорил о жене. Он встретил жену.',
        )
        hits = lemmas_matching_guess(payload, lemma_of('евгений'), normalize_surface('евгений'))
        self.assertNotIn('жена', hits)

    def test_sour_cream_forms_do_not_read_as_swept(self):
        # Complaint #415: «метал» opened «Сметана» through «сметаны», a short
        # participle of сметать.
        tokens = tokenize_text('Сметана, много сметаны, сметан, сметанного соуса.')
        self.assertEqual(matching_lemmas(tokens, 'метал'), set())
        self.assertEqual(matching_lemmas(tokens, 'метла'), set())
        self.assertIn('сметана', matching_lemmas(tokens, 'сметанный'))

    def test_non_russian_cyrillic_is_not_russian(self):
        from games.puzzles.censorly.lexical.match import ANALYZER

        for token in ('мова', 'сонце', 'що', 'місто', 'від', 'Apis', 'DNA'):
            self.assertFalse(ANALYZER.is_russian(token), token)
        self.assertTrue(ANALYZER.is_russian('ДНК'))
        self.assertFalse(opens('Белов', 'белый'))


class IndexAgreesWithMatcherTests(SimpleTestCase):
    """The article index proposes every token the matcher would open.

    A layer that opens a pair must give both words a shared index key;
    otherwise gameplay (which only checks the index's candidates) silently
    misses the opening, as the reverse lexeme once did (потоков → поток).
    """

    _LEADS = Path(__file__).resolve().parent / 'censorly_testdata' / 'leads'
    _EXTRA = (
        'есть', 'быть', 'потоков', 'Планка', '5', 'пять', 'X', 'кг', 'фр', 'нем',
        'он', 'нём', 'первое', 'два', 'второй', 'Москва', 'московский', 'в', 'век',
    )

    def test_every_opening_is_a_candidate(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, ArticleIndex

        for path in sorted(self._LEADS.glob('*.txt')):
            payload = build_puzzle_payload(wiki_title='', body_text=path.read_text(encoding='utf-8'))
            entries = tuple(dict.fromkeys(
                (tok.get('surface') or '', tok.get('lemma') or '')
                for tok in payload['body_tokens'] if tok.get('kind') == 'content'
            ))
            index = ArticleIndex(entries, include_pronouns=True)
            for surface in sorted({surface for surface, _lemma in entries} | set(self._EXTRA)):
                guess = ANALYZER.guess(surface)
                candidates = set(index.candidate_ids(guess, include_near_misses=False))
                missed = [
                    index.surfaces[word_id]
                    for word_id, word in enumerate(index.words)
                    if word_id not in candidates and MATCHER.relation(guess, word)
                ]
                self.assertEqual(missed, [], f'{path.name}: {surface}')

    def test_inflected_guess_opens_its_citation_form(self):
        tokens = tokenize_text('Теорема о потоке. Поток поля.')
        self.assertIn('поток', matching_lemmas(tokens, 'потоков'))
        tokens = tokenize_text('Постоянная Планк ввёл.')
        self.assertTrue(matching_lemmas(tokens, 'Планка'))


class SenseAuditTests(SimpleTestCase):
    def test_alternants_stay_core_and_drifted_roots_are_flagged(self):
        from games.puzzles.censorly.offline.tools.review.sense_audit import classify

        roots = {
            'тянуть': ('тя',), 'тяга': ('тяг',), 'тяжка': ('тяж',), 'вытягивать': ('тяг',),
            'состязание': ('состяза',), 'состязаться': ('состяза',),
            'дерн': ('дерн',), 'дерновый': ('дерн',),
        }
        groups = {
            g.root: g.kind
            for g in classify(list(roots), lambda lemma: roots[lemma], {}, ['тяг', 'тяж'])
        }
        self.assertEqual(groups['тя'], 'core')
        self.assertEqual(groups['тяж'], 'core')
        self.assertEqual(groups['состяза'], 'fused')
        self.assertEqual(groups['дерн'], 'foreign')


class SenseCoherenceTests(SimpleTestCase):
    def test_unlinked_component_is_a_candidate_and_the_frequent_one_is_core(self):
        from games.puzzles.censorly.offline.tools.review.sense_coherence import split_cluster

        related = {
            'мнение': {'мнить'}, 'мнить': {'мнение'},
            'сомнение': {'сомневаться'}, 'сомневаться': {'сомнение'},
        }
        freq = {'мнение': 500, 'сомнение': 300}
        core, candidates = split_cluster(
            {'мнение', 'мнить', 'сомнение', 'сомневаться', 'возомнить'}, related, freq,
        )
        self.assertEqual(core, {'мнение', 'мнить'})
        # возомнить has no Wiktionary list: no evidence either way.
        self.assertEqual(candidates, [{'сомнение', 'сомневаться'}])
        self.assertEqual(split_cluster({'мнение', 'мнить'}, related, freq), (set(), []))

    def test_reviewed_table_parses(self):
        from games.puzzles.censorly.offline.tools.review.sense_coherence import load_reviewed

        reviewed = load_reviewed()
        self.assertTrue(reviewed)
        self.assertTrue(all(key[1] == '-' or key[1].startswith(('sense:', 'root:', 'fam:')) for key in reviewed))

    def test_sense_assignment_reading_may_name_a_family_with_a_bar(self):
        from games.puzzles.censorly.lexical.reviewed.table import SenseAssignmentTable

        split = SenseAssignmentTable._split
        self.assertEqual(split('sense:immerse|fam:груж|груз'), ('sense:immerse', 'fam:груж|груз'))
        self.assertEqual(split('fam:груж|груз|sense:immerse'), ('fam:груж|груз', 'sense:immerse'))
        self.assertEqual(split('sense:a|sense:b'), ('sense:a', 'sense:b'))
        for name in split('sense:immerse|fam:груж|груз'):
            self.assertTrue(SenseAssignmentTable.NAME_RE.fullmatch(name), name)
        self.assertFalse(SenseAssignmentTable.NAME_RE.fullmatch('sense:a|b'))

    def test_big_families_are_split_or_reviewed_as_one_meaning(self):
        from games.puzzles.censorly.offline.tools.review import sense_coherence

        single = sense_coherence.load_single_families()
        found = set(sense_coherence.big_unsplit_families()) - set(single)
        self.assertFalse(
            sorted(found),
            'big families with no sense: split them or add them to sense_single_families.tsv '
            '(sense_coherence --checks)',
        )
        stale = set(single) & sense_coherence.sensed_families()
        self.assertFalse(sorted(stale), 'sense_single_families.tsv names a family that is split now')
        unknown = set(single) - {family for family, _sense in sense_coherence.clusters()}
        self.assertFalse(sorted(unknown), 'sense_single_families.tsv names an unknown family')

    def test_cut_readings_are_reviewed(self):
        from games.puzzles.censorly.offline.tools.review import sense_coherence

        found = set(sense_coherence.cut_readings())
        listed = set(sense_coherence.load_cut_readings())
        self.assertFalse(
            sorted(found - listed),
            'a sense cuts these lemmas off the other family they are filed under: share the sense, '
            'pick one family in reviewed_derived_roots.tsv, or add them to sense_cut_readings.tsv '
            '(sense_coherence --checks)',
        )
        self.assertFalse(sorted(listed - found), 'sense_cut_readings.tsv lists a reading that is no longer cut')

    def test_cut_reading_needs_a_family_relative_with_the_sense(self):
        from unittest import mock

        from games.puzzles.censorly.offline.tools.review import sense_coherence

        found = {
            ('купа', 'sense:bathe'): {'купаться', 'выкупать'},
            ('куп', sense_coherence.BARE): {'купить'},
            ('куп', 'sense:bathe'): {'выкупать'},
            ('ут', 'sense:duck'): {'утка', 'уточка'},
            ('теч', 'sense:duck'): {'уточка'},
        }
        assignments = {'купаться': ('sense:bathe',), 'выкупать': ('sense:bathe',), 'утка': ('sense:duck',),
                       'уточка': ('sense:duck',)}
        with mock.patch.object(sense_coherence, 'clusters', return_value=found), \
                mock.patch('games.puzzles.censorly.lexical.splits.ASSIGNMENTS', assignments):
            cut = sense_coherence.cut_readings()
        # выкупать lost купить; уточка has no relative under теч to lose.
        self.assertEqual(cut, {('выкупать', 'куп'): 'sense:bathe'})


class ArticleAuditTests(SimpleTestCase):
    def test_candidate_sources_find_the_words_players_complained_about(self):
        from games.puzzles.censorly.offline.tools.review.article_audit import Vocabulary

        vocab = Vocabulary({'майкрософт': 5, 'физик': 4, 'химик': 4, 'шань': 2, 'волга': 9, 'пропажа': 3})
        # #342: Microsoft is typed in Cyrillic.
        self.assertIn('майкрософт', vocab.transliterations('microsoft'))
        # #346, #347: halves of a compound.
        self.assertEqual(vocab.parts('физикохимик'), {'физик', 'химик'})
        # #351: the same name with another ending, not every word with the same start.
        self.assertEqual(vocab.ending_neighbours('шане'), {'шань'})
        self.assertNotIn('пропажа', vocab.ending_neighbours('проппа'))
        # #435, #412: the base form of a name, with or without an ending.
        self.assertIn('пропп', vocab.base_forms('проппа'))
        self.assertIn('волга', vocab.base_forms('волго'))

    def test_rootless_words_list_only_what_the_matcher_keeps_closed(self):
        from games.puzzles.censorly.offline.tools.review.article_audit import Vocabulary, sweep

        payload = build_puzzle_payload(
            wiki_title='Физикохимик',
            body_text='Физикохимик работал в Microsoft. Физикохимик любил реку.',
        )
        vocab = Vocabulary({'майкрософт': 5, 'физик': 4, 'химик': 4, 'река': 50, 'речка': 9})
        audit = sweep(payload, guesses={'река': 50}, vocab=vocab)
        rows = {row['lemma']: [c['word'] for c in row['candidates']] for row in audit.rootless}
        self.assertEqual(sorted(rows['физикохимик']), ['физик', 'химик'])
        self.assertEqual(rows['microsoft'], ['майкрософт'])
        # река has a root: the root list covers it, not this one.
        self.assertNotIn('река', rows)

    def test_jev_is_asked_about_the_reading_the_guess_opened(self):
        from games.puzzles.censorly.lexical.match import ANALYZER
        from games.puzzles.censorly.offline.tools.review.article_audit import matched_reading, root_cause

        target = ANALYZER.target('сел', article_lemma='сесть')
        plain = {}
        # «сёл» is stored as сесть; сельский opens it as село.
        self.assertEqual(matched_reading(ANALYZER.guess('сельский'), target, 'сесть', plain, True), 'село')
        self.assertEqual(matched_reading(ANALYZER.guess('сидеть'), target, 'сесть', plain, True), 'сесть')
        self.assertEqual(root_cause('fam:сел+sense:review_village'), 'sense:review_village')
        self.assertEqual(root_cause('fam:бег|беж'), 'fam:бег|беж')
        self.assertEqual(root_cause(''), '')

    def test_root_questions_use_the_meaning_in_the_sentence(self):
        from games.puzzles.censorly.offline.tools.review.article_audit import Audit, apply_meanings

        audit = Audit(title='t', tokens=1, guesses=1)
        audit.root = [
            {'guess': 'сельский', 'surfaces': 'сел', 'target': 'сесть', 'reading': 'сесть', 'via': 'село'},
            {'guess': 'часто', 'surfaces': 'чащу', 'target': 'чаща', 'reading': 'чаща', 'via': 'частить'},
        ]
        audit.lemma = [
            {'surface': 'сел', 'lemma': 'сесть', 'choice': 'село', 'confidence': 1.0},
            {'surface': 'чащу', 'lemma': 'чаща', 'choice': 'чаща', 'confidence': 0.9},
        ]
        apply_meanings(audit)
        self.assertEqual([row['reading'] for row in audit.root], ['село', 'чаща'])


class DeadSoulsAuditTests(SimpleTestCase):
    """Pairs the article audit of «Мёртвые души» found (2026-12-11)."""

    def assertPairs(self, pairs):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for guess, surface, lemma, expected in pairs:
            with self.subTest(guess=guess, surface=surface):
                relation = MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(surface, article_lemma=lemma))
                self.assertEqual(bool(relation), expected, relation)

    def test_homographic_forms_open_only_the_sentence_reading(self):
        self.assertPairs([
            # «Мёртвые души»: удушье, душитель opened the title.
            ('душить', 'души', 'душа', False), ('удушье', 'души', 'душа', False),
            ('душитель', 'душу', 'душа', False), ('душа', 'души', 'душа', True),
            ('душевный', 'души', 'душа', True),
            ('быль', 'были', 'быть', False), ('былина', 'были', 'быть', False),
            ('быть', 'были', 'быть', True), ('бывать', 'были', 'быть', True),
            ('понос', 'поношенные', 'поносить', False), ('носить', 'поношенные', 'поносить', True),
            ('износ', 'поношенные', 'поносить', True),
        ])

    def test_sense_splits(self):
        self.assertPairs([
            ('урод', 'урождённой', 'уродить', False), ('уродливый', 'уродился', 'уродиться', False),
            ('рождение', 'урождённой', 'урождённый', True),
            ('черника', 'черновые', 'черновой', False), ('черновик', 'черновые', 'черновой', True),
            ('датчик', 'дав', 'дать', False), ('выдающийся', 'переданной', 'передать', False),
            ('выдающихся', 'дав', 'дать', False),
            ('выдать', 'выдающего', 'выдавать', True),
            ('звание', 'призывает', 'призывать', False), ('призвание', 'призывает', 'призывать', False),
            ('призыв', 'призывает', 'призывать', True),
            ('путешествовать', 'попутешествовав', 'попутешествовать', True),
            ('выступление', 'уступил', 'уступить', False), ('приступ', 'уступил', 'уступить', False),
            ('уступка', 'уступил', 'уступить', True), ('ступень', 'уступы', 'уступ', True),
            ('прикладной', 'заклада', 'заклад', False), ('вклад', 'заклада', 'заклад', True),
            ('оклад', 'заклада', 'заклад', False), ('приклад', 'заклада', 'заклад', False),
            ('класть', 'заклада', 'заклад', True), ('окладной', 'оклад', 'оклад', True),
        ])

    def test_the_surname_tolstoy_and_the_adjective_are_apart(self):
        from games.puzzles.censorly.text.normalize import lemma_of

        self.assertEqual(lemma_of('Толстой'), 'толстой')
        # Lowercase words are not names: «толстой коркой», «боков», «черновыми».
        self.assertEqual(lemma_of('толстой'), 'толстый')
        self.assertEqual(lemma_of('боков'), 'бок')
        self.assertEqual(lemma_of('черновыми'), 'черновой')
        self.assertEqual(lemma_of('вера'), 'вера')
        self.assertPairs([
            ('толстый', 'Толстому', 'толстой', False), ('толщина', 'Толстому', 'толстой', False),
            ('толстой', 'Толстому', 'толстой', True), ('толстовский', 'Толстому', 'толстой', True),
            ('толстяк', 'толстой', 'толстый', True), ('толстый', 'толстому', 'толстый', True),
        ])

    def test_povesti_is_the_noun_unless_an_infinitive_is_governed(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for text, lemma in (
            ('без «Повести о капитане Копейкине».', 'повесть'), ('Сборник включает три повести.', 'повесть'),
            ('Он решил повести отряд в бой.', 'повести'), ('Нужно повести детей домой.', 'повести'),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    [t['lemma'] for t in tokenize_text(text) if t['surface'].lower() == 'повести'], [lemma],
                )
        self.assertPairs([
            ('повесть', 'Повести', 'повесть', True), ('повествование', 'Повести', 'повесть', True),
            ('водить', 'Повести', 'повесть', False), ('повод', 'Повести', 'повесть', False),
            ('вести', 'повести', 'повести', True),
        ])

    def test_a_written_yo_settles_the_lemma(self):
        from games.puzzles.censorly.text.normalize import lemma_of

        self.assertEqual(lemma_of('чёрт'), 'черт')
        self.assertEqual(lemma_of('черт'), 'черта')
        self.assertPairs([('черты', 'чёрт', 'черт', False), ('черти', 'чёрт', 'черт', True)])

    def test_existential_est_after_a_pronoun_subject(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for text, lemma in (
            ('Везде, где он есть, появляется запах.', 'быть'), ('Он есть.', 'быть'),
            ('Я есть хочу.', 'есть'), ('Она хочет есть.', 'есть'), ('Им пора есть, а не говорить.', 'есть'),
        ):
            with self.subTest(text=text):
                self.assertEqual([t['lemma'] for t in tokenize_text(text) if t['surface'] == 'есть'], [lemma])
