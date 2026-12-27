import json
from datetime import datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase
from django.urls import resolve

from games.daily.catalog.word_salad import (
    WORD_SALAD_DEFAULT_PUBLISH_START,
    WORD_SALAD_PUBLISH_START_TAG,
    get_word_salad_hub_context,
    is_word_salad_number_published,
    word_salad_number_for_date,
    word_salad_publish_at,
    word_salad_publish_start,
)
from games.daily.page.section import WORD_SALAD_GAME_ID
from games.models import CheckerType, Game, GameTaskGroup, HTMLPage, Project, Task, TaskGroup
from games.puzzles.salad.rules import validate_puzzle
from games.puzzles.salad.sheet import parse_word_salad_csv
from games.sections.hub import (
    DAILY_NAV_SECTION_IDS,
    SECTION_HUB_META,
    get_word_salad_section_hub_card,
)
from games.sections.paths import section_hub_path, section_last_path

MOSCOW = ZoneInfo('Europe/Moscow')

SAMPLE_CSV = '''#,a,c,d,e,f,g,h,i
1,,В,А,Р,А,,КОСТРОМА,Города России
,,О,К,Т,М,,САМАРА,
,,Т,С,Р,А,,РОСТОВ,
,,П,О,М,С,,МОСКВА,
,,,,,,,ТОМСК,
,,,,,,,ПСКОВ,
,,,,,,,ОМСК,
,,,,,,,ОРСК,
6,,Т,М,Р,Н,,ВЕНЕРА,Планеты
,,Н Т Р Е,А,И,У,,НЕПТУН,
,,Р,С,Т,П,,УРАН,
,,Е,Н,Е,В,,САТУРН,
,,,,,,,МАРС,
,,,,,,,ТАТУИН,
'''


class WordSaladDailyLogicTests(SimpleTestCase):
    def _game(self, start=WORD_SALAD_DEFAULT_PUBLISH_START):
        return Game(tags={WORD_SALAD_PUBLISH_START_TAG: start})

    def test_number_for_date(self):
        game = self._game()
        self.assertIsNone(
            word_salad_number_for_date(
                game, datetime(2026, 8, 22, tzinfo=MOSCOW).date()
            )
        )
        self.assertEqual(
            word_salad_number_for_date(
                game, datetime(2026, 8, 23, tzinfo=MOSCOW).date()
            ),
            1,
        )
        self.assertEqual(
            word_salad_number_for_date(
                game, datetime(2026, 8, 24, tzinfo=MOSCOW).date()
            ),
            2,
        )

    def test_publish_at(self):
        game = self._game()
        pub1 = word_salad_publish_at(game, 1)
        pub2 = word_salad_publish_at(game, 2)
        self.assertEqual(pub1.date().isoformat(), '2026-08-23')
        self.assertEqual(pub2.date().isoformat(), '2026-08-24')

    def test_is_published(self):
        game = self._game()
        before = datetime(2026, 8, 22, 23, 0, tzinfo=MOSCOW)
        after = datetime(2026, 8, 23, 1, 0, tzinfo=MOSCOW)
        self.assertFalse(is_word_salad_number_published(game, 1, before))
        self.assertTrue(is_word_salad_number_published(game, 1, after))
        self.assertFalse(is_word_salad_number_published(game, 2, after))

    def test_hub_context_today(self):
        game = self._game()
        now = datetime(2026, 8, 23, 12, 0, tzinfo=MOSCOW)
        ctx = get_word_salad_hub_context(game, published_numbers={'1', '2'}, now=now)
        self.assertEqual(ctx['salad_cta_number'], '1')
        self.assertTrue(ctx['salad_is_today'])
        self.assertEqual(ctx['salad_status'], 'today')
        self.assertEqual(ctx['salad_section_url'], '/salad/')
        self.assertEqual(ctx['salad_play_url'], '/salad/last/')

    def test_hub_context_latest_when_today_missing(self):
        game = self._game()
        now = datetime(2026, 8, 24, 12, 0, tzinfo=MOSCOW)
        ctx = get_word_salad_hub_context(game, published_numbers={'1'}, now=now)
        self.assertEqual(ctx['salad_cta_number'], '1')
        self.assertFalse(ctx['salad_is_today'])
        self.assertEqual(ctx['salad_status'], 'latest')
        self.assertEqual(ctx['salad_play_url'], '/salad/last/')


class WordSaladSheetParseTests(SimpleTestCase):
    def test_parses_grid_words_and_theme(self):
        salads = parse_word_salad_csv(SAMPLE_CSV)
        self.assertEqual(sorted(salads), [1, 6])
        first = salads[1]
        self.assertEqual(first['theme'], 'Города России')
        self.assertEqual(len(first['grid']), 16)
        self.assertEqual(first['grid'][:4], ['В', 'А', 'Р', 'А'])
        self.assertIn('МОСКВА', first['words'])
        self.assertEqual(len(first['words']), 8)

    def test_packed_cell_uses_first_letter(self):
        salads = parse_word_salad_csv(SAMPLE_CSV)
        grid = salads[6]['grid']
        self.assertEqual(grid[4:8], ['Н', 'А', 'И', 'У'])
        validate_puzzle(grid, salads[6]['words'])


class WordSaladSectionTests(TestCase):
    def _ensure_login_modal_deps(self):
        from allauth.socialaccount.models import SocialApp
        from django.contrib.sites.models import Site

        Project.objects.get_or_create(pk='main', defaults={})
        site = Site.objects.get_current()
        for provider in ('google', 'vk', 'yandex'):
            app, _ = SocialApp.objects.get_or_create(
                provider=provider,
                defaults={'name': provider, 'client_id': 'test', 'secret': 'test'},
            )
            app.sites.add(site)
        for name in (
            'Правила Десяточки',
            'Правила турнирного режима',
            'Правила тренировочного режима',
        ):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})

    def test_game_exists_after_migration(self):
        game = Game.objects.filter(id=WORD_SALAD_GAME_ID, project_id='sections').first()
        self.assertIsNotNone(game)
        self.assertEqual(game.name, 'Салатик')
        self.assertEqual(game.outside_name, 'Салатик')
        self.assertIsNotNone(word_salad_publish_start(game))
        self.assertEqual(
            word_salad_publish_start(game).date().isoformat(),
            '2026-08-23',
        )
        page = HTMLPage.objects.filter(name='section_tutorial_word_salad').first()
        self.assertIsNotNone(page)
        self.assertIn('Салатик', page.html)
        self.assertIn('КОТ', page.html)
        self.assertIn('<strong>одной темы</strong>', page.html)
        self.assertIn('<strong>по алфавиту</strong>', page.html)
        self.assertIn('Список ответов расположен', page.html)
        self.assertNotIn('Справа — список ответов', page.html)
        self.assertEqual(game.section_default_rules_id, 'section_tutorial_word_salad')

    def test_hub_meta_and_daily_order(self):
        self.assertEqual(
            DAILY_NAV_SECTION_IDS,
            ('ladder', WORD_SALAD_GAME_ID, 'censorly', 'cryptic', 'alphabetty', 'poroshki', 'advent'),
        )
        meta = SECTION_HUB_META[WORD_SALAD_GAME_ID]
        self.assertEqual(meta['title'], 'Салатики')
        self.assertEqual(meta['ph_icon'], 'bowl-food')
        self.assertEqual(meta['format_credit_url'], 'https://wordsalad.online')
        self.assertEqual(meta['format_credit_name'], 'wordsalad.online')
        self.assertEqual(meta['format_credit_text'], 'Салатиков')
        self.assertFalse(SECTION_HUB_META['ladder'].get('wide'))
        self.assertTrue(SECTION_HUB_META['replacements'].get('wide'))
        self.assertFalse(bool(meta.get('wide')))
        self.assertEqual(section_hub_path(WORD_SALAD_GAME_ID), '/salad/')
        self.assertEqual(section_last_path(WORD_SALAD_GAME_ID), '/salad/last/')
        self.assertEqual(
            SECTION_HUB_META['ladder']['description'],
            'Восстановите цепочку слов: подсказки перемешаны, каждая связывает два соседних слова.',
        )
        salad_live = resolve('/salad/live-state/')
        games_live = resolve('/games/salad/live-state/')
        self.assertEqual(salad_live.kwargs['game_id'], WORD_SALAD_GAME_ID)
        self.assertEqual(games_live.kwargs['game_id'], WORD_SALAD_GAME_ID)
        self.assertEqual(salad_live.func, games_live.func)
        resp = self.client.get('/word_salad/', follow=False)
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp['Location'], '/salad/')

    def test_hub_card_today(self):
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        now = datetime(2026, 8, 23, 12, 0, tzinfo=MOSCOW)
        card = get_word_salad_section_hub_card(
            game, published_numbers={'1'}, now=now,
        )
        self.assertEqual(card['title'], 'Салатики')
        self.assertEqual(card['ph_icon'], 'bowl-food')
        self.assertEqual(card['cta_label'], 'Сегодняшний Салатик')
        self.assertTrue(card['is_today'])
        self.assertEqual(card['play_url'], '/salad/last/')

    def test_unpublished_play_404(self):
        CheckerType.objects.get_or_create(pk='word_salad')
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        tg = TaskGroup.objects.create(label='future', points=1)
        Task.objects.create(
            task_group=tg,
            number='1',
            task_type='word_salad',
            checker=CheckerType.objects.get(pk='word_salad'),
            checker_data='{"grid":["A","B","C","D","H","G","F","E","I","J","K","L","P","O","N","M"],"words":["ABCDEFGHIJKLMNOP"]}',
            points=1,
        )
        GameTaskGroup.objects.create(game=game, task_group=tg, number='999', name='Салатик #999')
        resp = self.client.get('/salad/999/')
        self.assertEqual(resp.status_code, 404)

    def test_play_shows_format_credit(self):
        CheckerType.objects.get_or_create(pk='word_salad')
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        tg = TaskGroup.objects.create(label='salad-1', points=1)
        Task.objects.create(
            task_group=tg,
            number='1',
            task_type='word_salad',
            checker=CheckerType.objects.get(pk='word_salad'),
            checker_data='{"grid":["A","B","C","D","H","G","F","E","I","J","K","L","P","O","N","M"],"words":["ABCDEFGHIJKLMNOP"]}',
            points=1,
        )
        GameTaskGroup.objects.create(game=game, task_group=tg, number='1', name='Салатик #1')
        self._ensure_login_modal_deps()
        resp = self.client.get('/salad/1/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('https://wordsalad.online', html)
        self.assertIn('wordsalad.online', html)
        self.assertIn('мы благодарны им за идею Салатиков', html)

    def test_play_page_includes_section_rules_modal(self):
        CheckerType.objects.get_or_create(pk='word_salad')
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        tg = TaskGroup.objects.create(label='salad-rules', points=1)
        Task.objects.create(
            task_group=tg,
            number='1',
            task_type='word_salad',
            checker=CheckerType.objects.get(pk='word_salad'),
            checker_data='{"grid":["A","B","C","D","H","G","F","E","I","J","K","L","P","O","N","M"],"words":["ABCDEFGHIJKLMNOP"]}',
            points=1,
        )
        GameTaskGroup.objects.create(game=game, task_group=tg, number='1', name='Салатик #1')
        self._ensure_login_modal_deps()
        resp = self.client.get('/salad/1/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('data-rules-open', html)
        self.assertIn('id="rules-modal"', html)
        # "Все задания" returns to the card of this puzzle in the archive.
        self.assertIn('href="/salad/#salad-1" class="new-tg-back__link', html)
        self.assertIn('КОТ', html)
        self.assertIn('Дана сетка', html)
        self.assertIn('<strong>одной темы</strong>', html)
        self.assertIn('<strong>по алфавиту</strong>', html)
        game.theme = 'Сетка 4×4: найдите все слова по соседним буквам.'
        game.save(update_fields=['theme'])
        resp = self.client.get('/salad/1/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertRegex(
            html,
            r'<div class="new-daily-game-header__title-wrap">\s*'
            r'<h1[^>]*>[\s\S]*?</h1>\s*'
            r'<button[^>]+class="new-rules-trigger new-rules-trigger--compact"',
        )
        self.assertIn('new-daily-game-header__description', html)

    def test_section_tutorial_html_uses_default_rules_after_rename(self):
        from games.site.pages import _section_tutorial_html_for_game

        game = Game.objects.select_related('section_default_rules').get(id=WORD_SALAD_GAME_ID)
        self.assertEqual(game.id, 'salad')
        self.assertEqual(game.section_default_rules_id, 'section_tutorial_word_salad')
        self.assertNotEqual(
            game.section_default_rules_id,
            'section_tutorial_' + game.id,
        )
        html = _section_tutorial_html_for_game(game)
        self.assertIsNotNone(html)
        self.assertIn('КОТ', html)
        # The rules end with the guide to the four find categories.
        self.assertIn('Что бывает найдено', html)
        for label in ('Ответ', 'Находка вне зачёта', 'Почти ответ', 'Находка не по теме'):
            self.assertIn(label, html)
        self.assertLess(html.index('КОТ'), html.index('Что бывает найдено'))

    def test_guide_is_only_for_the_salad(self):
        from games.site.pages import with_salad_find_guide

        self.assertEqual(with_salad_find_guide('<p>Лесенка</p>', 'ladder'), '<p>Лесенка</p>')
        self.assertEqual(with_salad_find_guide('', WORD_SALAD_GAME_ID), '')

    def test_archive_cards_show_theme_and_word_count(self):
        from django.template.loader import render_to_string

        from games.site.pages.hub.cards import _ladder_task_group_rows

        CheckerType.objects.get_or_create(pk='word_salad')
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        tg = TaskGroup.objects.create(label='salad-theme', points=1)
        Task.objects.create(
            task_group=tg,
            number='1',
            task_type='word_salad',
            checker=CheckerType.objects.get(pk='word_salad'),
            checker_data=json.dumps({
                'grid': ['A', 'B', 'C', 'D', 'H', 'G', 'F', 'E', 'I', 'J', 'K', 'L', 'P', 'O', 'N', 'M'],
                'words': ['КОСТРОМА', 'САМАРА', 'РОСТОВ', 'МОСКВА', 'ТОМСК', 'ПСКОВ'],
            }, ensure_ascii=False),
            theme='Города России',
            points=1,
        )
        link = GameTaskGroup.objects.create(
            game=game, task_group=tg, number='1', name='Салатик #1',
        )
        link.n_tasks = 1
        rows = _ladder_task_group_rows(
            [link], game, item_label='Салатик',
        )
        self.assertEqual(
            (rows[0]['card_title'], rows[0]['card_number'], rows[0]['card_extra']),
            ('Города России', '№1', '6 слов'),
        )
        html = render_to_string(
            'site/_task_group_rows.html',
            {'task_group_rows': rows, 'game': game},
        )
        self.assertIn('<strong class="new-task__title">Города России</strong>', html)
        self.assertIn('<span>6 слов</span>', html)

        self._ensure_login_modal_deps()
        resp = self.client.get('/salad/')
        self.assertEqual(resp.status_code, 200)
        page = resp.content.decode('utf-8')
        self.assertIn('<strong class="new-task__title">Города России</strong>', page)
        self.assertIn(
            'Найдите в сетке 4×4 все слова на одну тему, проводя дорожки по соседним буквам.',
            page,
        )

    def test_archive_cards_render_squares_and_elapsed(self):
        from django.template.loader import render_to_string

        CheckerType.objects.get_or_create(pk='word_salad')
        game = Game.objects.get(id=WORD_SALAD_GAME_ID)
        html = render_to_string(
            'site/_task_group_rows.html',
            {
                'game': game,
                'task_group_rows': [{
                    'number': '1',
                    'play_url': '/salad/1/',
                    'title': 'Салатик №1',
                    'card_title': 'Города России',
                    'card_number': '№1',
                    'card_extra': '6 слов',
                    'result_squares': '🟩2️⃣',
                    'elapsed_label': '3м 46с',
                    'is_fully_solved': True,
                    'row_class': 'new-task--solved',
                }],
            },
        )
        self.assertIn('Города России', html)
        self.assertIn('🟩2️⃣', html)
        self.assertIn('⏱️ 3м 46с', html)

    def test_hub_includes_salad_card(self):
        self._ensure_login_modal_deps()
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('Салатики', html)
        self.assertIn('ph-bowl-food', html)
        self.assertIn('/salad/', html)
        self.assertLess(html.find('Салатик'), html.find('Алфавитка'))
        self.assertIn('new-hub-sections-grid--daily', html)
        self.assertLess(html.find('Лесенки'), html.find('Салатики'))
        self.assertLess(html.find('Салатики'), html.find('Цензурки'))
        self.assertLess(html.find('Цензурки'), html.find('Алфавитки'))
        # The first-visit recommendation now lives in the single compact
        # onboarding block above the daily grid, not on the Salad card itself.
        self.assertNotIn('new-hub-section--recommended', html)
        self.assertIn(
            'Восстановите цепочку слов: подсказки перемешаны, каждая связывает два соседних слова.',
            html,
        )
