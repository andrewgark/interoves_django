"""One support page for every daily game schedule (games/console/http/daily_views.py)."""

import json
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import reverse

from games.console.games import censorly as censorly_svc, ladder as ladder_svc
from games.console.http import daily_views
from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.daily.catalog.alphabetty import ALPHABETTY_GAME_ID
from games.daily.catalog.ladder import LADDER_GAME_ID
from games.daily.catalog.week_task import WEEK_TASK_GAME_ID
from games.daily.page.section import WORD_SALAD_GAME_ID
from games.models import CheckerType, Game, GameTaskGroup, LadderOffer, Profile, Project, Task, TaskGroup
from games.puzzles.censorly.ids import CENSORLY_GAME_ID, CENSORLY_TAGS_KEY

GAME_IDS = {
    'ladders': LADDER_GAME_ID,
    'word_salad': WORD_SALAD_GAME_ID,
    'alphabetty': ALPHABETTY_GAME_ID,
    'week_tasks': WEEK_TASK_GAME_ID,
    'censorly': CENSORLY_GAME_ID,
}


def _game(game_id):
    project, _ = Project.objects.get_or_create(pk='sections')
    game, _ = Game.objects.get_or_create(pk=game_id, defaults={
        'name': game_id, 'outside_name': game_id, 'theme': 'test', 'project': project,
        'author': 'test', 'is_ready': True, 'is_playable': True, 'is_tournament': False,
        'rules': None, 'tournament_rules': None, 'general_rules': None, 'section_default_rules': None,
    })
    return game


def _post(client, name, body=None, **kwargs):
    return client.post(reverse(f'support:{name}', kwargs=kwargs or None),
                       data=json.dumps(body or {}), content_type='application/json')


class DailyConsoleContractTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='main')
        for checker in ('raddle', 'censorly'):
            CheckerType.objects.get_or_create(pk=checker)
        for game_id in GAME_IDS.values():
            _game(game_id)
        cls.staff = User.objects.create_user('daily_staff', 's@ex.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='S', last_name='T')
        Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)[0].user_set.add(cls.staff)

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.staff)

    def test_registry_matches_game_constants(self):
        self.assertEqual(daily_views.GAME_IDS, GAME_IDS)
        self.assertEqual(set(daily_views.CONSOLES), set(GAME_IDS))

    def test_every_dashboard_uses_the_shared_page(self):
        for key in daily_views.CONSOLES:
            with self.subTest(game=key):
                response = self.client.get(reverse(f'support:{key}'))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, 'support/daily_schedule.html')
                self.assertContains(response, 'id="dc-config"')
                self.assertContains(response, 'id="dc-rows"')
                self.assertContains(response, 'js/support_daily_console.js')
                endpoints = response.context['console_config']['endpoints']
                for op in ('reorder', 'publish_start', 'delete', 'defer', 'restore', 'create'):
                    self.assertIn(op, endpoints)
                self.assertNotContains(response, ' · ')

    def test_offer_games_show_sent_and_revision_tabs(self):
        for key in ('ladders', 'word_salad', 'alphabetty'):
            with self.subTest(game=key):
                response = self.client.get(reverse(f'support:{key}'))
                self.assertContains(response, 'data-tab="sent"')
                self.assertContains(response, 'data-tab="revision"')
                self.assertIn('offer_accept', response.context['console_config']['endpoints'])
                self.assertIn('reset_progress', response.context['console_config']['endpoints'])

    def test_edit_query_opens_the_editor(self):
        response = self.client.get(reverse('support:ladders') + '?edit=42')
        self.assertEqual(response.context['console_config']['initialEdit'], 42)

    def test_publish_start_answers_rows_for_every_game(self):
        for key in daily_views.CONSOLES:
            with self.subTest(game=key):
                response = _post(self.client, f'{key}_publish_start', {'publish_start': '2099-01-05'})
                self.assertEqual(response.status_code, 200, response.content)
                data = response.json()
                self.assertTrue(data['ok'])
                self.assertEqual(data['publish_start'], '2099-01-05')
                self.assertIsInstance(data['rows'], list)

    def test_errors_are_json_for_every_game(self):
        for key in daily_views.CONSOLES:
            with self.subTest(game=key):
                missing = _post(self.client, f'{key}_defer', link_id=999999)
                self.assertEqual(missing.status_code, 400)
                self.assertFalse(missing.json()['ok'])
                self.assertTrue(missing.json()['error'])
                bad = self.client.post(reverse(f'support:{key}_reorder'), data='[]', content_type='application/json')
                self.assertEqual(bad.status_code, 400)
                self.assertFalse(bad.json()['ok'])

    def test_anonymous_is_sent_to_login(self):
        anonymous = Client()
        for key in daily_views.CONSOLES:
            with self.subTest(game=key):
                self.assertEqual(anonymous.get(reverse(f'support:{key}')).status_code, 302)
                self.assertEqual(_post(anonymous, f'{key}_reorder', {'order': []}).status_code, 302)

    def test_ladder_schedule_round_trip_answers_rows(self):
        ladder_svc.set_publish_start('2099-01-01')
        created = _post(self.client, 'ladders_create', {'at_number': 1, 'words': ['КОТ', 'РОТ'], 'hints': ['к→р']}).json()
        link_id = created['item']['link_id']
        self.assertEqual([row['link_id'] for row in created['rows']], [link_id])
        deferred = _post(self.client, 'ladders_defer', link_id=link_id).json()
        self.assertTrue(deferred['rows'][0]['is_deferred'])
        restored = _post(self.client, 'ladders_restore', link_id=link_id).json()
        self.assertFalse(restored['rows'][0]['is_deferred'])
        detail = self.client.get(reverse('support:ladders_detail', args=[link_id])).json()
        self.assertEqual(detail['item']['words'], ['КОТ', 'РОТ'])
        stale = _post(self.client, 'ladders_reorder', {'order': [link_id, 999999]})
        self.assertEqual(stale.status_code, 400)
        self.assertIn('обновите страницу', stale.json()['error'])
        deleted = _post(self.client, 'ladders_delete', link_id=link_id).json()
        self.assertEqual(deleted['rows'], [])

    def test_reorder_keeps_published_prefix_for_every_game(self):
        from games.console.http.schedule import reorder_schedule

        ladder_svc.set_publish_start('2000-01-01')
        first = ladder_svc.create_ladder(at_number=1, words=['КОТ', 'РОТ'], hints=['к→р'])
        second = ladder_svc.create_ladder(at_number=2, words=['ДОМ', 'СОМ'], hints=['д→с'])
        with self.assertRaisesMessage(ladder_svc.LadderSupportError, 'Нельзя менять порядок уже вышедших'):
            reorder_schedule(
                game=ladder_svc.get_ladder_game(), ordered_link_ids=[second['link_id'], first['link_id']],
                list_rows=ladder_svc.list_ladder_rows, renumber_links=ladder_svc._renumber_links,
                error_cls=ladder_svc.LadderSupportError,
            )

    def test_ladder_offer_save_keeps_emojis(self):
        from games.club.offers.ladder import create_offer, send_offer, update_offer_content

        author = User.objects.create_user('emoji_author', password='x')
        Profile.objects.create(user=author, first_name='Эмма', last_name='Автор',
                               telegram_handle='emma_author', telegram_verified=True)
        offer = create_offer(author)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'])
        send_offer(offer)
        response = _post(self.client, 'ladders_offer_save', {
            'words': ['КОТ', 'РОТ'], 'hints': ['к→р'], 'emojis': ['🐈', '👄'], 'comment': 'c',
        }, offer_id=offer.pk)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['offer']['emojis'], ['🐈', '👄'])
        self.assertEqual(LadderOffer.objects.get(pk=offer.pk).status, LadderOffer.STATUS_SENT)
        self.assertIn('revisions', response.json())


class CensorlyScheduleServiceTests(TestCase):
    def setUp(self):
        CheckerType.objects.get_or_create(pk='censorly')
        self.game = _game(CENSORLY_GAME_ID)
        censorly_svc.set_publish_start('2099-01-01')
        self.links = [self._slot(number) for number in (1, 2, 3)]

    def _slot(self, number):
        group = TaskGroup.objects.create(label=f'censorly:{number}', checker_id='censorly')
        Task.objects.create(task_group=group, number='1', task_type='censorly', checker_id='censorly',
                            answer=f'Статья {number}', tags={CENSORLY_TAGS_KEY: {'title': f'Статья {number}'}})
        return GameTaskGroup.objects.create(game=self.game, task_group=group, number=str(number), name=f'Цензурка #{number}')

    def test_delete_keeps_article_and_renumbers(self):
        rows = censorly_svc.delete_censorly(self.links[0].pk)
        self.assertEqual([(row.link_id, row.number) for row in rows], [(self.links[1].pk, 1), (self.links[2].pk, 2)])
        self.assertTrue(TaskGroup.objects.filter(pk=self.links[0].task_group_id).exists())

    def test_delete_deferred_compacts_the_deferred_queue(self):
        censorly_svc.defer_censorly(self.links[1].pk)
        censorly_svc.defer_censorly(self.links[2].pk)
        censorly_svc.delete_censorly(self.links[1].pk)
        left = GameTaskGroup.objects.get(pk=self.links[2].pk)
        self.assertTrue(left.is_deferred)
        self.assertEqual(left.deferred_number, '1')

    def test_replace_article_runs_the_authoring_pipeline(self):
        from games.puzzles.censorly.article.wiki import WikiArticle

        article = WikiArticle(title='Кошка', extract='Кошка — домашнее животное.', pageid=1, revid=2)
        with patch('games.console.games.censorly.fetch_article', return_value=article):
            rows = censorly_svc.replace_censorly_article(self.links[1].pk, 'Кошка')
        task = Task.objects.get(task_group_id=self.links[1].task_group_id, number='1')
        self.assertEqual(task.answer, 'Кошка')
        self.assertEqual(task.tags[CENSORLY_TAGS_KEY]['wiki_title'], 'Кошка')
        self.assertEqual(rows[1].name, 'Цензурка #2')

    def test_replace_rejects_published_issue(self):
        censorly_svc.set_publish_start('2000-01-01')
        with self.assertRaises(censorly_svc.CensorlySupportError):
            censorly_svc.replace_censorly_article(self.links[0].pk, 'Кошка')


class SlotTitlesTests(TestCase):
    def setUp(self):
        self.game = _game('titles_test')
        self.titles = daily_views_titles()

    def _link(self, number, name, label):
        group = TaskGroup.objects.create(label=label)
        return GameTaskGroup.objects.create(game=self.game, task_group=group, number=str(number), name=name)

    def test_auto_names_follow_the_number_and_custom_names_stay(self):
        auto = self._link(1, 'Задание недели #1', 'week_task:1')
        custom = self._link(2, 'Десяточка 12, круг 3', 'old-import')
        empty = self._link(3, '', '')
        self.titles.renumber([custom, empty, auto])
        rows = {link.pk: link for link in GameTaskGroup.objects.select_related('task_group')
                .filter(pk__in=[auto.pk, custom.pk, empty.pk])}
        self.assertEqual((rows[custom.pk].number, rows[custom.pk].name), ('1', 'Десяточка 12, круг 3'))
        self.assertEqual((rows[empty.pk].number, rows[empty.pk].name), ('2', 'Задание недели #2'))
        self.assertEqual((rows[auto.pk].number, rows[auto.pk].name), ('3', 'Задание недели #3'))
        self.assertEqual(
            [rows[pk].task_group.label for pk in (custom.pk, empty.pk, auto.pk)],
            ['week_task:1', 'week_task:2', 'week_task:3'],
        )

    def test_numbering_games_reset_hand_made_names(self):
        from games.console.games.ladder import TITLES

        link = self._link(1, 'Переименована в админке', 'x')
        TITLES.renumber([link])
        self.assertEqual(GameTaskGroup.objects.get(pk=link.pk).name, 'Лесенка #1')

    def test_auto_name_pattern(self):
        self.assertTrue(self.titles.is_auto_name('Задание недели #17'))
        self.assertTrue(self.titles.is_auto_name(''))
        self.assertFalse(self.titles.is_auto_name('Задание недели #17: финал'))


def daily_views_titles():
    from games.console.games.week import TITLES

    return TITLES
