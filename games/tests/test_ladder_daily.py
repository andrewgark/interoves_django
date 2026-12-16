from datetime import datetime
from zoneinfo import ZoneInfo

from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from games.daily.catalog.ladder import (
    LADDER_PUBLISH_START_TAG,
    get_ladder_hub_context,
    is_ladder_number_published,
    ladder_number_for_date,
    ladder_publish_at,
    ladder_publish_start,
)
from games.models import DailyGameDifficulty, Game, Task, TaskGroup


class LadderDailyLogicTests(SimpleTestCase):
    def _game(self, start='2026-07-08T00:00:00+03:00'):
        return Game(tags={LADDER_PUBLISH_START_TAG: start})

    def test_number_for_date(self):
        game = self._game()
        self.assertIsNone(ladder_number_for_date(game, datetime(2026, 7, 7, tzinfo=ZoneInfo('Europe/Moscow')).date()))
        self.assertEqual(ladder_number_for_date(game, datetime(2026, 7, 8, tzinfo=ZoneInfo('Europe/Moscow')).date()), 1)
        self.assertEqual(ladder_number_for_date(game, datetime(2026, 7, 9, tzinfo=ZoneInfo('Europe/Moscow')).date()), 2)

    def test_publish_at(self):
        game = self._game()
        pub1 = ladder_publish_at(game, 1)
        pub2 = ladder_publish_at(game, 2)
        self.assertEqual(pub1.date().isoformat(), '2026-07-08')
        self.assertEqual(pub2.date().isoformat(), '2026-07-09')

    def test_is_published(self):
        game = self._game()
        before = datetime(2026, 7, 7, 23, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        after = datetime(2026, 7, 8, 1, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        self.assertFalse(is_ladder_number_published(game, 1, before))
        self.assertTrue(is_ladder_number_published(game, 1, after))
        self.assertFalse(is_ladder_number_published(game, 2, after))
        self.assertIsNone(ladder_publish_at(game, 6824270918737837))
        self.assertFalse(is_ladder_number_published(game, 6824270918737837, after))

    def test_open_without_start_still_rejects_invalid_numbers(self):
        game = self._game(start=None)
        now = datetime(2026, 7, 8, 1, 0, tzinfo=ZoneInfo('Europe/Moscow'))

        self.assertTrue(is_ladder_number_published(game, 1, now))
        for number in ('invalid', None, 0, -1, 100_001):
            with self.subTest(number=number):
                self.assertFalse(is_ladder_number_published(game, number, now))

    def test_hub_context_today(self):
        game = self._game()
        now = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        ctx = get_ladder_hub_context(game, published_numbers={'1', '2'}, now=now)
        self.assertEqual(ctx['ladder_cta_number'], '1')
        self.assertTrue(ctx['ladder_is_today'])
        self.assertEqual(ctx['ladder_status'], 'today')
        self.assertEqual(ctx['ladder_section_url'], '/ladder/')
        self.assertEqual(ctx['ladder_play_url'], '/ladder/last/')

    def test_hub_context_latest_when_today_missing(self):
        game = self._game()
        now = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        ctx = get_ladder_hub_context(game, published_numbers={'1'}, now=now)
        self.assertEqual(ctx['ladder_cta_number'], '1')
        self.assertFalse(ctx['ladder_is_today'])
        self.assertEqual(ctx['ladder_status'], 'latest')
        self.assertEqual(ctx['ladder_play_url'], '/ladder/last/')


class LadderGameMigrationTests(TestCase):
    def test_ladder_game_exists_after_migration(self):
        game = Game.objects.filter(id='ladder', project_id='sections').first()
        self.assertIsNotNone(game)
        self.assertEqual(game.name, 'Лесенка')
        self.assertIsNotNone(ladder_publish_start(game))


class GameTaskGroupNumberOrderTests(TestCase):
    def test_order_queryset_by_number(self):
        from games.models import GameTaskGroup, Project

        Project.objects.get_or_create(id='sections')
        project = Project.objects.get(id='sections')
        game, _ = Game.objects.get_or_create(
            id='ladder_sort_test',
            defaults={'name': 't', 'author': 't', 'project': project},
        )
        for n in (10, 2, 1, 20):
            tg = TaskGroup.objects.create(label=f't{n}')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=str(n), name=f'#{n}')
        ordered = GameTaskGroup.order_queryset_by_number(
            GameTaskGroup.objects.filter(game=game)
        )
        self.assertEqual(list(ordered.values_list('number', flat=True)), ['1', '2', '10', '20'])
        ordered_desc = GameTaskGroup.order_queryset_by_number(
            GameTaskGroup.objects.filter(game=game), reverse=True
        )
        self.assertEqual(list(ordered_desc.values_list('number', flat=True)), ['20', '10', '2', '1'])
        game.delete()

    def test_python_and_queryset_ordering_match_for_deferred_links(self):
        from games.models import GameTaskGroup, Project

        Project.objects.get_or_create(id='sections')
        project = Project.objects.get(id='sections')
        game, _ = Game.objects.get_or_create(
            id='ladder_deferred_sort_test',
            defaults={'name': 't', 'author': 't', 'project': project},
        )
        links = []
        for number, is_deferred, deferred_number in (
            ('2', False, ''),
            ('10002', True, '2'),
            ('1', False, ''),
            ('10001', True, '1'),
        ):
            task_group = TaskGroup.objects.create(label=f'{number}-{deferred_number}')
            links.append(GameTaskGroup.objects.create(
                game=game,
                task_group=task_group,
                number=number,
                name=number,
                is_deferred=is_deferred,
                deferred_number=deferred_number,
            ))

        queryset = GameTaskGroup.objects.filter(game=game)
        python_order = GameTaskGroup.sorted_links(queryset, include_deferred=True)
        queryset_order = GameTaskGroup.order_queryset_by_number(
            queryset,
            include_deferred=True,
        )
        expected_ids = [links[2].pk, links[0].pk, links[3].pk, links[1].pk]
        self.assertEqual([link.pk for link in python_order], expected_ids)
        self.assertEqual(list(queryset_order.values_list('pk', flat=True)), expected_ids)
        game.delete()


class FilterPublishedLadderLinksTests(TestCase):
    def test_returns_queryset_compatible_with_order_queryset_by_number(self):
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo

        from games.daily.catalog.ladder import filter_published_ladder_links
        from games.models import GameTaskGroup

        game = Game.objects.get(id='ladder', project_id='sections')
        game.tags = {'ladder_publish_start': '2026-07-08T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        GameTaskGroup.objects.filter(game=game).delete()
        for n in (1, 2):
            tg = TaskGroup.objects.create(label=f'f{n}')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=str(n), name=f'#{n}')

        qs = GameTaskGroup.objects.filter(game=game)
        before = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch.object(timezone, 'now', return_value=before):
            published = filter_published_ladder_links(qs, game)
        self.assertTrue(hasattr(published, 'filter'))
        ordered = GameTaskGroup.order_queryset_by_number(published, reverse=True)
        self.assertEqual(list(ordered.values_list('number', flat=True)), ['1'])


class LadderSectionPageTests(TestCase):
    def test_ladder_archive_rows_show_first_and_last_words(self):
        from games.models import GameTaskGroup
        from games.site.pages.hub.cards import _ladder_task_group_rows

        game = Game.objects.get(id='ladder', project_id='sections')
        task_group = TaskGroup.objects.create(label='ladder-endpoints')
        link = GameTaskGroup.objects.create(
            game=game,
            task_group=task_group,
            number='321',
            name='#321',
        )
        link.n_tasks = 1
        Task.objects.create(
            task_group=task_group,
            number='1',
            task_type='raddle',
            checker_data=(
                '{"lengths":[5,7,5],"hints":["a","b"],'
                '"words":["ПАРИЖ","ФРАНЦИЯ","ДАКАР"]}'
            ),
        )
        DailyGameDifficulty.objects.update_or_create(
            placement=link,
            defaults={
                'n': 20,
                'stars': 4,
                'payload': {
                    'n': 20,
                    'stars': 4,
                    'is_visible': True,
                    'is_preliminary': False,
                },
            },
        )

        rows = _ladder_task_group_rows([link], game)

        self.assertEqual(rows[0]['card_title'], 'От ПАРИЖ до ДАКАР')
        self.assertEqual(rows[0]['card_number'], '№321')
        html = render_to_string(
            'site/_task_group_rows.html',
            {'task_group_rows': rows, 'game': game},
        )
        self.assertIn('<strong class="new-task__title">От ПАРИЖ до ДАКАР</strong>', html)
        self.assertIn('<span>№321</span>', html)
        self.assertNotIn('Лесенка №321', html)
        self.assertIn(
            'data-tooltip="Сложность: Сложная"',
            html,
        )
        self.assertEqual(html.count('class="ph-fill ph-brain"'), 4)
        # Five brains plus the one of the narrow-screen «🧠4» variant.
        self.assertEqual(html.count('ph-brain'), 6)

    def test_hub_section_task_group_links_ladder_does_not_crash(self):
        from games.site.pages.hub.cards import _hub_section_task_group_links

        game = Game.objects.filter(id='ladder', project_id='sections').first()
        self.assertIsNotNone(game)
        list(_hub_section_task_group_links(game))

    def test_section_ladder_redirects_to_ladder(self):
        resp = self.client.get('/section/ladder/')
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp['Location'], '/ladder/')

    def test_section_walls_redirects_to_walls(self):
        resp = self.client.get('/section/walls/')
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp['Location'], '/walls/')

    def test_games_walls_redirects_to_walls(self):
        resp = self.client.get('/games/walls/')
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp['Location'], '/walls/')

    def test_ladder_last_redirects_to_latest_published(self):
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo

        from games.models import GameTaskGroup

        game = Game.objects.get(id='ladder', project_id='sections')
        game.tags = {'ladder_publish_start': '2026-07-08T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        GameTaskGroup.objects.filter(game=game).delete()
        for n in (1, 2):
            tg = TaskGroup.objects.create(label=f'last{n}')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=str(n), name=f'#{n}')

        now = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch.object(timezone, 'now', return_value=now):
            resp = self.client.get('/ladder/last/')
            tagged = self.client.get('/ladder/last/?utm_campaign=io-ru-nov26&yclid=7')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/ladder/2/')
        self.assertEqual(tagged['Location'], '/ladder/2/?utm_campaign=io-ru-nov26&yclid=7')

    def test_ladder_last_without_published_goes_to_hub(self):
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo

        from games.models import GameTaskGroup

        game = Game.objects.get(id='ladder', project_id='sections')
        game.tags = {'ladder_publish_start': '2026-07-08T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        GameTaskGroup.objects.filter(game=game).delete()

        before = datetime(2026, 7, 7, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch.object(timezone, 'now', return_value=before):
            resp = self.client.get('/ladder/last/')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/ladder/')

    def test_walls_last_redirects_to_latest(self):
        from games.models import Game, GameTaskGroup, Project

        Project.objects.get_or_create(id='sections')
        project = Project.objects.get(id='sections')
        game, _ = Game.objects.get_or_create(
            id='walls',
            defaults={
                'name': 'Стены',
                'outside_name': 'Стены',
                'author': 't',
                'project': project,
                'is_ready': True,
                'is_playable': True,
            },
        )
        game.project = project
        game.is_ready = True
        game.is_playable = True
        game.save()
        GameTaskGroup.objects.filter(game=game).delete()
        for n in (3, 7):
            tg = TaskGroup.objects.create(label=f'walls-last-{n}')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=str(n), name=f'#{n}')
        self.assertTrue(game.has_access('see_game_preview', team=None))
        resp = self.client.get('/walls/last/')
        self.assertEqual(resp.status_code, 302, msg=getattr(resp, 'content', b'')[:200])
        self.assertEqual(resp['Location'], '/walls/7/')


class LadderResultsVisibilityTests(TestCase):
    def test_results_headers_exclude_unpublished_ladders(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from games.models import GameTaskGroup, Project
        from games.site.pages.results.compute import _results_table_headers_context

        Project.objects.get_or_create(id='sections')
        project = Project.objects.get(id='sections')
        game, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Лесенка',
                'author': 'Interoves',
                'project': project,
                'is_ready': True,
                'tags': {'ladder_publish_start': '2026-07-08T00:00:00+03:00'},
            },
        )
        game.tags = {'ladder_publish_start': '2026-07-08T00:00:00+03:00'}
        game.save(update_fields=['tags'])

        for n in (1, 2, 3):
            tg = TaskGroup.objects.create(label=f'l{n}')
            Task.objects.create(task_group=tg, number='1', text='x')
            GameTaskGroup.objects.create(game=game, task_group=tg, number=str(n), name=f'#{n}')

        before = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with self.settings(TIME_ZONE='Europe/Moscow'):
            from unittest.mock import patch
            with patch.object(timezone, 'now', return_value=before):
                headers = _results_table_headers_context(game)['task_groups']
        self.assertEqual([h.number for h in headers], ['1'])

        after = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch.object(timezone, 'now', return_value=after):
            headers = _results_table_headers_context(game)['task_groups']
        self.assertEqual([h.number for h in headers], ['1', '2'])
