"""Подсказки криптика: теги, черта с определением, затем вся разметка; 4 балла, по −1."""

from __future__ import annotations

from django.test import Client, SimpleTestCase, TestCase

from games.console.games.simple_daily_sections import console_for
from games.daily.catalog.cryptic import CRYPTIC_GAME_ID
from games.models import Attempt, GameTaskGroup, Hint, Task
from games.puzzles.cryptic.explain import explanation_html, hint_htmls, tags_for
from games.tests.test_advent import _cryptic_game, _user

CLUE = 'Пьяный мужчина же сокровище'
MARKUP = '*Пьяный* (мужчина же) | {сокровище}'
FORMULA = 'анаг[Пьяный](МУЖЧИНА ЖЕ)'


class HintHtmlTests(SimpleTestCase):
    def test_first_shows_only_tags(self):
        tags, _first, _second = hint_htmls(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula=FORMULA)
        self.assertIn('>Анаграмма</span>', tags)
        self.assertNotIn('cx-line', tags)
        self.assertNotIn('мужчина', tags)

    def test_second_shows_only_split_and_definition(self):
        _tags, first, second = hint_htmls(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula=FORMULA)
        self.assertIn('cx-split', first)
        self.assertIn('cx-seg--def', first)
        self.assertNotIn('cx-seg--ind', first)
        self.assertNotIn('cx-seg--fod', first)
        self.assertIn('мужчина же', first)
        for html in (first, second):
            self.assertNotIn('ЖЕМЧУЖИНА', html)
            self.assertNotIn('cx-steps', html)
            self.assertNotIn('data-cx-ids', html)
            self.assertNotIn('cx-tag', html)
        self.assertIn('cx-seg--ind', second)
        self.assertIn('cx-seg--fod', second)
        self.assertIn('анаграмма', second)

    def test_double_definition_marks_only_the_first(self):
        clue = 'Лучше, чтобы не отказывал вам политический институт'
        markup = '{Лучше, чтобы не отказывал вам} | {политический институт}'
        tags, first, second = hint_htmls(clue=clue, answer='ОРГАН', markup=markup, formula='ОРГАН')
        self.assertIn('Двойное определение', tags)
        self.assertEqual(first.count('cx-seg--def'), 1)
        self.assertEqual(second.count('cx-seg--def'), 2)

    def test_no_hints_without_a_checked_explanation(self):
        self.assertIsNone(hint_htmls(clue=CLUE, answer='ЖЕМЧУЖИНА', markup='', formula=''))
        self.assertIsNone(hint_htmls(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula='обр(X)'))


class CrypticHintPlayTests(TestCase):
    def setUp(self):
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        self.console = console_for(CRYPTIC_GAME_ID)
        self.item = self.console.create(at_number=1, fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        self.task = Task.objects.get(task_group_id=self.item['task_group_id'])

    def test_console_keeps_three_chained_hints(self):
        self.assertEqual(self.task.points, 4)
        self.assertEqual(self.task.task_group.points, 4)
        hints = sorted(Hint.objects.filter(task=self.task), key=lambda h: h.number)
        self.assertEqual([h.number for h in hints], ['1', '2', '3'])
        self.assertEqual([h.desc for h in hints], ['раскрыть теги', 'где определение', 'увидеть разбор'])
        self.assertEqual([h.points_penalty for h in hints], [1, 1, 1])
        self.assertEqual(list(hints[0].required_hints.all()), [])
        self.assertEqual(list(hints[1].required_hints.all()), [hints[0]])
        self.assertEqual(list(hints[2].required_hints.all()), [hints[1]])
        self.console.update(self.item['link_id'], fields={'markup': '', 'formula': ''})
        self.assertFalse(Hint.objects.filter(task=self.task).exists())

    def test_old_two_hints_keep_their_rows_and_move_down(self):
        from games.puzzles.cryptic.hints import sync_cryptic_hints

        Hint.objects.filter(task=self.task).delete()
        definition = Hint.objects.create(task=self.task, number='1', desc='где определение', points_penalty=1)
        surface = Hint.objects.create(task=self.task, number='2', desc='увидеть разбор', points_penalty=1)
        surface.required_hints.set([definition])
        sync_cryptic_hints(self.task)
        hints = {h.desc: h for h in Hint.objects.filter(task=self.task)}
        self.assertEqual(len(hints), 3)
        self.assertEqual(hints['где определение'].pk, definition.pk)
        self.assertEqual(hints['где определение'].number, '2')
        self.assertEqual(hints['увидеть разбор'].pk, surface.pk)
        self.assertEqual(hints['увидеть разбор'].number, '3')
        self.assertEqual(hints['раскрыть теги'].number, '1')
        self.assertEqual(list(hints['где определение'].required_hints.all()), [hints['раскрыть теги']])

    def test_day_not_yet_backfilled_maps_hints_by_desc(self):
        Hint.objects.filter(task=self.task).delete()
        definition = Hint.objects.create(task=self.task, number='1', desc='где определение', points_penalty=1)
        surface = Hint.objects.create(task=self.task, number='2', desc='увидеть разбор', points_penalty=1)
        surface.required_hints.set([definition])
        client = Client()
        client.force_login(_user('cryptic_old_day'))
        page = client.get('/cryptic/1/')
        self.assertContains(page, 'Узнать, где определение')
        self.assertNotContains(page, 'Раскрыть приёмы')
        client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '1', 'game_id': 'cryptic'})
        page = client.get('/cryptic/1/')
        self.assertContains(page, 'Подсказка: где определение')
        self.assertNotContains(page, '>Анаграмма</span>')
        self.assertContains(page, 'Увидеть разбор')

    def test_each_hint_costs_a_point(self):
        client = Client()
        client.force_login(_user('cryptic_hinter'))
        page = client.get('/cryptic/1/')
        # Кнопка 💡 рядом с «Проверить», общей панели подсказок нет; тегов до подсказки не видно.
        self.assertContains(page, 'cryptic-hint-btn')
        self.assertContains(page, 'Раскрыть приёмы')
        self.assertNotContains(page, 'data-hints-toggle')
        self.assertNotContains(page, 'cx-explain--hint')
        self.assertNotContains(page, '>Анаграмма</span>')
        too_early = client.post('/send_hint_attempt/{}/'.format(self.task.pk),
                                {'hint_number': '2', 'game_id': 'cryptic'}).json()
        self.assertEqual(too_early['status'], 'not_all_required_hints_taken')
        res = client.post('/send_hint_attempt/{}/'.format(self.task.pk),
                          {'hint_number': '1', 'game_id': 'cryptic'}).json()
        self.assertEqual(res['status'], 'ok')
        page = client.get('/cryptic/1/')
        self.assertContains(page, 'cx-explain--hint', count=1)
        self.assertContains(page, '>Анаграмма</span>')
        self.assertContains(page, 'Узнать, где определение')
        client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '2', 'game_id': 'cryptic'})
        page = client.get('/cryptic/1/')
        # Теги остаются, определение встаёт под ними.
        self.assertContains(page, 'cx-explain--hint', count=2)
        self.assertContains(page, '>Анаграмма</span>')
        self.assertContains(page, 'Увидеть разбор')
        client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '3', 'game_id': 'cryptic'})
        page = client.get('/cryptic/1/')
        # Третья заменяет вторую, а не встаёт под ней; кнопок больше нет.
        self.assertContains(page, 'cx-explain--hint', count=2)
        self.assertContains(page, 'cx-seg--fod')
        self.assertNotContains(page, 'cryptic-hint-btn')
        client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'жемчужина', 'game_id': 'cryptic'})
        game = GameTaskGroup.objects.get(pk=self.item['link_id']).game
        info = Attempt.manager.get_attempts_info(
            team=None, user=page.wsgi_request.user, task=self.task, mode='general', game=game,
        )
        self.assertEqual(info.get_result_points(), 1)
        page = client.get('/cryptic/1/')
        self.assertNotContains(page, 'cx-explain--hint')
        # После решения теги стоят над разбором.
        self.assertContains(page, '>Анаграмма</span>')
        self.assertContains(page, '💡💡💡 Взято 3 подсказки')
        self.assertNotContains(page, '🟥')

    def test_solved_without_hints_shows_tags(self):
        client = Client()
        client.force_login(_user('cryptic_clean_tags'))
        client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'жемчужина', 'game_id': 'cryptic'})
        page = client.get('/cryptic/1/')
        self.assertContains(page, '>Анаграмма</span>')

    def test_console_rows_carry_tags(self):
        row = next(r for r in self.console.rows() if r.link_id == self.item['link_id'])
        self.assertEqual([tag['name'] for tag in row.to_dict()['tags']], ['Анаграмма'])
        self.assertEqual(row.tags[0]['about'], 'Буквы куска фразы переставлены.')

    def test_share_lines_count_attempts_and_hints(self):
        for name, numbers, line in (('clean', (), '🔄 2 попытки'), ('one', ('1',), '💡 Взята 1 подсказка')):
            client = Client()
            client.force_login(_user('cryptic_' + name))
            for number in numbers:
                client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': number, 'game_id': 'cryptic'})
            client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'жемчуг', 'game_id': 'cryptic'})
            client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'жемчужина', 'game_id': 'cryptic'})
            page = client.get('/cryptic/1/')
            self.assertContains(page, '🔑 Криптик №1')
            self.assertContains(page, '🔄 2 попытки')
            self.assertContains(page, line)
            self.assertNotContains(page, '🟩')
            self.assertNotContains(page, 'Без подсказок')
            self.assertContains(page, 'data-share-card=')
            self.assertContains(page, 'data-share-copy-image')

    def test_wrong_answer_keeps_attempts_list_closed(self):
        client = Client()
        client.force_login(_user('cryptic_wrong'))
        page = client.get('/cryptic/1/')
        self.assertContains(page, 'data-skip-attempts-open="1"')
        self.assertNotContains(page, 'cryptic-hint-btn__cost')
        self.assertContains(page, 'Криптик №1')
        self.assertNotContains(page, 'Криптики №1')


class CrypticHintEditorTests(TestCase):
    def setUp(self):
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        self.console = console_for(CRYPTIC_GAME_ID)

    def test_preview_shows_all_hints(self):
        from games.daily.catalog.cryptic import cryptic_editor_preview

        html = cryptic_editor_preview(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula=FORMULA)['html']
        self.assertEqual(html.count('cx-hint-preview__title'), 3)
        self.assertIn('Подсказка: приёмы', html)
        self.assertIn('Подсказка: где определение', html)
        broken = cryptic_editor_preview(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula='обр(X)')
        self.assertNotIn('cx-hint-preview', broken['html'])

    def test_hint_text_follows_the_breakdown_not_the_stored_row(self):
        item = self.console.create(at_number=1, fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        task = Task.objects.get(task_group_id=item['task_group_id'])
        Hint.objects.filter(task=task).update(text='<p>устарело</p>')
        client = Client()
        client.force_login(_user('cryptic_fresh'))
        for number in ('1', '2'):
            client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': number, 'game_id': 'cryptic'})
        page = client.get('/cryptic/1/')
        self.assertNotContains(page, 'устарело')
        self.assertContains(page, 'cx-explain--hint', count=2)
        self.assertContains(page, 'Подсказка: где определение')

    def test_console_summary_counts_hints_of_solvers(self):
        item = self.console.create(at_number=1, fields={
            'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА', 'markup': MARKUP, 'formula': FORMULA,
        })
        task = Task.objects.get(task_group_id=item['task_group_id'])
        for name, numbers in (('a', ()), ('b', ('1',)), ('c', ('1', '2', '3'))):
            client = Client()
            client.force_login(_user('cryptic_sum_' + name))
            for number in numbers:
                client.post('/send_hint_attempt/{}/'.format(task.pk), {'hint_number': number, 'game_id': 'cryptic'})
            client.post('/send_attempt/{}/'.format(task.pk), {'text': 'жемчужина', 'game_id': 'cryptic'})
        row = next(r for r in self.console.rows() if r.link_id == item['link_id'])
        self.assertIn('Решили 3, с 💡 2, с 💡💡 1, с 💡💡💡 1', row.summary)


class CrypticTagTests(SimpleTestCase):
    def tags(self, clue, answer, markup, formula):
        return tags_for(clue=clue, answer=answer, markup=markup, formula=formula)

    def test_tags_follow_the_formula_in_rules_order(self):
        self.assertEqual(self.tags(CLUE, 'ЖЕМЧУЖИНА', MARKUP, FORMULA), ['Анаграмма'])
        self.assertEqual(
            self.tags('Спор внутри центра Сколково', 'РАСКОЛ',
                      '{Спор} | *внутри* (центра Сколково)', 'скрыт[внутри](ЦЕНТРА СКОЛКОВО)=РАСКОЛ'),
            ['Спрятанное слово'],
        )

    def test_several_tags_and_plain_plus(self):
        tags = self.tags(
            'Щека обнимает кота, обратный сон котлета', 'ЩЕКОТКАНОС',
            '(Щека) *обнимает* (кота), *обратный* (сон) | {котлета}',
            'вокруг[обнимает](ЩЕКА, КОТА=КОТ) + обр[обратный](СОН)',
        )
        self.assertEqual(tags, ['Наоборот', 'Вставка'])

    def test_substitution_but_not_a_word_form(self):
        self.assertEqual(self.tags('Река это по', 'ПО', '(Река) | {это по}', 'РЕКА=ПО'), ['Подстановка'])
        self.assertEqual(
            self.tags('Эдгар, затем рог у порога', 'ПОРОГ', '(Эдгар), *затем* (рог) | {у порога}',
                      'склеить[затем](ЭДГАР=ПО, РОГ)'),
            ['Подстановка'],
        )
        self.assertEqual(
            self.tags('Моя фигура 0 лет назад', 'ТЕЛО', '{Моя фигура} | (0 лет) *назад*', 'обр[назад](0=О + ЛЕТ)'),
            ['Наоборот', 'Подстановка'],
        )
        # КОТА=КОТ — та же основа в нужной форме.
        tags = self.tags(
            'Щека обнимает кота, обратный сон котлета', 'ЩЕКОТКАНОС',
            '(Щека) *обнимает* (кота), *обратный* (сон) | {котлета}',
            'вокруг[обнимает](ЩЕКА, КОТА=КОТ) + обр[обратный](СОН)',
        )
        self.assertNotIn('Подстановка', tags)

    def test_middle(self):
        self.assertEqual(self.tags('Сердце Мадонны река', 'ДОН', '*Сердце* (Мадонны) | {река}', 'сер[Сердце](МАДОННЫ)'),
                         ['Середина'])

    def test_one_edge_letter_is_singular(self):
        self.assertEqual(self.tags('Начало лета ес роща', 'ЛЕС', '*Начало* (лета) (ес) | {роща}', 'нач[Начало](ЛЕТА) + ЕС'),
                         ['Первая буква'])
        self.assertEqual(self.tags('Конец мая корь якорь', 'ЯКОРЬ', '*Конец* (мая) (корь) | {якорь}', 'кон[Конец](МАЯ) + КОРЬ'),
                         ['Последняя буква'])
        self.assertEqual(self.tags('Начало лето с роща', 'ЛЕС', '*Начало* (лето) (с) | {роща}', 'нач2[Начало](ЛЕТО) + С'),
                         ['Первые буквы'])
        html = explanation_html(clue='Начало лета ес роща', answer='ЛЕС', markup='*Начало* (лета) (ес) | {роща}',
                                formula='нач[Начало](ЛЕТА) + ЕС')
        self.assertIn('первая буква', html)
        self.assertNotIn('первые буквы', html)

    def test_every_tag_has_an_explanation_on_hover(self):
        from games.puzzles.cryptic.explain import TAG_ABOUT, TAG_ORDER

        self.assertEqual(set(TAG_ORDER), set(TAG_ABOUT))
        html = explanation_html(clue=CLUE, answer='ЖЕМЧУЖИНА', markup=MARKUP, formula=FORMULA)
        self.assertIn('data-tooltip="Буквы куска фразы переставлены."', html)

    def test_charade_is_not_a_trick(self):
        # Куски встают рядом сами: ни «КОТ ЛЕТ», ни «+», ни склеить[затем] не дают приёма.
        self.assertEqual(self.tags('Кот лет котлета', 'КОТЛЕТ', '(Кот) (лет) | {котлета}', 'КОТ ЛЕТ'), [])
        self.assertEqual(self.tags('Кот лет котлета', 'КОТЛЕТ', '(Кот) (лет) | {котлета}', 'КОТ + ЛЕТ'), [])

    def test_double_definition_and_lit(self):
        self.assertEqual(
            self.tags('Родник открывает замок', 'КЛЮЧ', '{Родник} | {открывает замок}', 'КЛЮЧ'),
            ['Двойное определение'],
        )
        self.assertEqual(
            self.tags('Головы сладко отдыхают ночью!', 'СОН',
                      '{*Головы* (сладко отдыхают ночью)}!', 'нач[Головы](СЛАДКО ОТДЫХАЮТ НОЧЬЮ)'),
            ['Первые буквы', '&lit'],
        )
        self.assertEqual(
            self.tags('Прайд вёл назад!', 'ЛЕВ', '{Прайд (вёл) *назад*}!', 'обр[назад](ВЁЛ)'),
            ['Наоборот', 'Semi-&lit'],
        )

    def test_no_tags_without_a_checked_explanation(self):
        self.assertEqual(self.tags(CLUE, 'ЖЕМЧУЖИНА', MARKUP, 'обр(X)'), [])
        self.assertEqual(self.tags(CLUE, 'ЖЕМЧУЖИНА', '', ''), [])

    def test_explanation_shows_tags_escaped(self):
        html = explanation_html(clue='Прайд вёл назад!', answer='ЛЕВ', markup='{Прайд (вёл) *назад*}!',
                                formula='обр[назад](ВЁЛ)')
        self.assertIn('tabindex="0">Semi-&amp;lit</span>', html)


class CrypticResultsLinkTests(TestCase):
    def test_pager_names_one_cryptic(self):
        from games.models import Game
        from games.task_group.navigation import task_group_page_nav_context

        for game_id, label in (('cryptic', 'Криптик'), ('ladder', 'Лесенка'), ('censorly', 'Цензурка')):
            context = task_group_page_nav_context(Game(id=game_id, name='x', project_id='sections'))
            self.assertEqual(context['task_group_pager_label'], label)

    def test_day_links_its_results_table(self):
        from allauth.socialaccount.models import SocialApp
        from django.contrib.sites.models import Site

        site, _ = Site.objects.get_or_create(id=1, defaults={'domain': 'testserver', 'name': 'test'})
        for provider in ('google', 'vk', 'yandex'):
            app, _ = SocialApp.objects.get_or_create(provider=provider, defaults={'name': provider, 'client_id': 't', 'secret': 't'})
            app.sites.add(site)
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        console_for(CRYPTIC_GAME_ID).create(at_number=1, fields={'clue': CLUE, 'answer': 'ЖЕМЧУЖИНА'})
        page = Client().get('/cryptic/1/')
        self.assertEqual(page.status_code, 200)
        self.assertIn('href="/cryptic/1/results/"', page.content.decode())
        self.assertEqual(Client().get('/cryptic/1/results/').status_code, 200)
