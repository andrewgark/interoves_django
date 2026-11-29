from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.console.people.search import parse_search_query, search
from games.models import (
    Attempt,
    BugReport,
    Game,
    GameTaskGroup,
    HTMLPage,
    Profile,
    Project,
    Task,
    TaskGroup,
    Team,
    TicketRequest,
)


def _ensure_reference_rows():
    Project.objects.get_or_create(pk='main', defaults={})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})


class SupportAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='support_team', visible_name='Support Team')
        cls.game = Game.objects.create(
            id='support_game',
            name='Support Game',
            author='test',
        )
        cls.task_group = TaskGroup.objects.create(label='Support TG')
        cls.task = Task.objects.create(task_group=cls.task_group, number='1', text='Q', checker_data='')
        cls.staff = User.objects.create_user('support_staff', 'staff@example.com', 'secret')
        cls.other = User.objects.create_user('support_other', 'other@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='S', last_name='T')
        Profile.objects.create(user=cls.other, first_name='O', last_name='R')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)
        Attempt.manager.create(
            team=cls.team,
            task=cls.task,
            game=cls.game,
            text='answer',
            status='Ok',
            points=10,
        )

    def setUp(self):
        self.client = Client()

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse('support:hub'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/support/login/', response.url)

    def test_support_login_page_renders(self):
        response = self.client.get(reverse('support:login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Support Console')
        self.assertContains(response, 'username')

    def test_user_without_group_gets_403(self):
        self.assertTrue(self.client.login(username='support_other', password='secret'))
        response = self.client.get(reverse('support:hub'))
        self.assertEqual(response.status_code, 403)

    def test_group_member_can_open_hub(self):
        self.assertTrue(self.client.login(username='support_staff', password='secret'))
        response = self.client.get(reverse('support:hub'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Support Console')

    def test_superuser_can_open_hub(self):
        admin = User.objects.create_superuser('support_admin', 'admin@example.com', 'secret')
        Profile.objects.create(user=admin, first_name='A', last_name='D')
        self.assertTrue(self.client.login(username='support_admin', password='secret'))
        response = self.client.get(reverse('support:hub'))
        self.assertEqual(response.status_code, 200)

    def test_game_console_json_endpoints_reject_non_object_payloads(self):
        self.client.force_login(self.staff)
        endpoints = (
            ('word_salad_create', {}),
            ('word_salad_offer_revision', {'offer_id': 1}),
            ('ladders_create', {}),
            ('ladders_offer_revision', {'offer_id': 1}),
            ('ladders_link_revision', {'link_id': 1}),
            ('alphabetty_offer_save', {'offer_id': 1}),
            ('alphabetty_generate', {}),
            ('alphabetty_unban', {}),
            ('week_tasks_generate', {}),
            ('week_tasks_unban', {}),
            ('social_publish', {'post_id': 1}),
        )
        for route_name, kwargs in endpoints:
            with self.subTest(endpoint=route_name):
                response = self.client.post(
                    reverse(f'support:{route_name}', kwargs=kwargs),
                    data='[]',
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)


class SupportSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='alpha_squad', visible_name='Alpha Squad')

    def test_parse_team_prefix(self):
        self.assertEqual(parse_search_query('team:alpha'), ('team', 'alpha'))

    def test_search_finds_team(self):
        hits = search('alpha')
        kinds = [h.kind for h in hits]
        self.assertIn('team', kinds)


class SupportPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='page_team', visible_name='Page Team')
        cls.other_team = Team.objects.create(name='other_page_team', visible_name='Other Page Team')
        cls.game = Game.objects.create(
            id='page_game',
            name='Page Game',
            author='test',
        )
        cls.task_group = TaskGroup.objects.create(label='Page TG')
        cls.task = Task.objects.create(task_group=cls.task_group, number='2', text='Q2', checker_data='')
        cls.staff = User.objects.create_user('page_staff', 'page@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='P', last_name='S')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)
        Attempt.manager.create(
            team=cls.team,
            task=cls.task,
            game=cls.game,
            text='hello support',
            status='Wrong',
            points=0,
        )
        Attempt.manager.create(
            team=cls.other_team,
            task=cls.task,
            game=cls.game,
            text='foreign team activity',
            status='Ok',
            points=10,
        )

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='page_staff', password='secret'))

    def test_actor_team_page(self):
        url = reverse('support:actor_team', kwargs={'team_name': 'page_team'})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Page Team')
        self.assertContains(response, 'hello support')
        self.assertNotContains(response, 'foreign team activity')

    def test_game_dashboard(self):
        url = reverse('support:game', kwargs={'game_id': 'page_game'})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'page_game')
        self.assertContains(response, 'hello support')

    def test_hub_search_team(self):
        response = self.client.get(reverse('support:hub'), {'q': 'page_team'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Page Team')


class SupportPreviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='preview_team', visible_name='Preview Team')
        cls.game = Game.objects.create(id='preview_game', name='Preview Game', author='test')
        cls.task_group = TaskGroup.objects.create(label='Preview TG')
        GameTaskGroup.objects.create(
            game=cls.game,
            task_group=cls.task_group,
            number='1',
            name='First TG',
        )
        cls.task = Task.objects.create(task_group=cls.task_group, number='1', text='Preview Q', checker_data='')
        cls.staff = User.objects.create_user('preview_staff', 'preview@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='P', last_name='V')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)
        Attempt.manager.create(
            team=cls.team,
            task=cls.task,
            game=cls.game,
            text='preview answer',
            status='Ok',
            points=5,
        )

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='preview_staff', password='secret'))

    def test_preview_game_lists_task_groups(self):
        url = reverse('support:preview_game', kwargs={'game_id': 'preview_game'})
        response = self.client.get(url, {'team': 'preview_team', 'mode': 'team'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'First TG')
        self.assertContains(response, 'Открыть preview')

    def test_preview_task_group_shows_actor_state(self):
        url = reverse(
            'support:preview_task_group',
            kwargs={'game_id': 'preview_game', 'task_group_number': '1'},
        )
        response = self.client.get(url, {'team': 'preview_team', 'mode': 'team'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Support preview')
        self.assertContains(response, 'Preview Team')
        self.assertContains(response, 'Preview Q')

    def test_preview_requires_actor(self):
        url = reverse(
            'support:preview_task_group',
            kwargs={'game_id': 'preview_game', 'task_group_number': '1'},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)


class SupportPendingActionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='pending_team', visible_name='Pending Team', tickets=0)
        cls.game = Game.objects.create(id='pending_game', name='Pending Game', author='test')
        cls.task_group = TaskGroup.objects.create(label='Pending TG')
        cls.task = Task.objects.create(task_group=cls.task_group, number='1', text='Q', checker_data='')
        cls.staff = User.objects.create_user('pending_staff', 'pending@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='P', last_name='S')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)
        cls.attempt = Attempt.manager.create(
            team=cls.team,
            task=cls.task,
            game=cls.game,
            text='pending answer',
            status='Pending',
            points=0,
        )
        cls.ticket = TicketRequest.objects.create(
            team=cls.team,
            tickets=2,
            money=4000,
            status='Pending',
        )
        cls.bug = BugReport.objects.create(
            task=cls.task,
            game=cls.game,
            team=cls.team,
            text='something broken',
            status='Pending',
        )

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='pending_staff', password='secret'))

    def test_pending_page_lists_items(self):
        response = self.client.get(reverse('support:pending'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Посылка #{}'.format(self.attempt.pk))
        self.assertContains(response, 'Билет #{}'.format(self.ticket.pk))
        self.assertContains(response, 'Баг #{}'.format(self.bug.pk))

    def test_set_ok_action_is_disabled(self):
        url = reverse('support:action')
        response = self.client.post(url, {
            'kind': 'attempt',
            'id': self.attempt.pk,
            'action': 'set_ok',
            'next': reverse('support:pending'),
        })
        self.assertEqual(response.status_code, 302)
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.status, 'Pending')

    def test_ticket_accept_action(self):
        url = reverse('support:action')
        response = self.client.post(url, {
            'kind': 'ticket',
            'id': self.ticket.pk,
            'action': 'ticket_accept',
            'next': reverse('support:pending'),
        })
        self.assertEqual(response.status_code, 302)
        self.ticket.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.ticket.status, 'Accepted')
        self.assertEqual(self.team.tickets, 2)

    def test_bug_reviewed_action(self):
        url = reverse('support:action')
        response = self.client.post(url, {
            'kind': 'bug',
            'id': self.bug.pk,
            'action': 'bug_reviewed',
            'next': reverse('support:pending'),
        })
        self.assertEqual(response.status_code, 302)
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.status, 'Reviewed')

    def test_bug_fixed_action(self):
        url = reverse('support:action')
        response = self.client.post(url, {
            'kind': 'bug',
            'id': self.bug.pk,
            'action': 'bug_fixed',
            'next': reverse('support:pending'),
        })
        self.assertEqual(response.status_code, 302)
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.status, 'Fixed')

    def test_pending_page_has_fixed_button(self):
        response = self.client.get(reverse('support:pending'))
        self.assertContains(response, 'value="bug_fixed"')


class SupportPhase4Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.team = Team.objects.create(name='live_team', visible_name='Live Team')
        cls.stuck_team = Team.objects.create(name='stuck_team', visible_name='Stuck Team')
        now = timezone.now()
        cls.game = Game.objects.create(
            id='live_game',
            name='Live Game',
            author='test',
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=2),
        )
        cls.task_group = TaskGroup.objects.create(label='Live TG')
        cls.task = Task.objects.create(
            task_group=cls.task_group,
            number='1',
            text='Live Q',
            checker_data='',
            task_type='replacements_lines',
        )
        GameTaskGroup.objects.create(game=cls.game, task_group=cls.task_group, number='1', name='TG1')
        cls.staff = User.objects.create_user('live_staff', 'live@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='L', last_name='S')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)
        Attempt.manager.create(
            team=cls.team,
            task=cls.task,
            game=cls.game,
            text='{"line_index":0}',
            status='Partial',
            points=1,
        )
        from games.models import Registration
        Registration.objects.create(game=cls.game, team=cls.stuck_team)

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='live_staff', password='secret'))

    def test_live_page(self):
        response = self.client.get(reverse('support:live'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'live_game')

    def test_live_feed_json(self):
        response = self.client.get(reverse('support:live_feed_json'), {'hours': 2})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('rows', data)
        attempt_rows = [r for r in data['rows'] if r.get('kind') == 'attempt']
        self.assertTrue(attempt_rows)
        row = attempt_rows[0]
        self.assertIn('submission_text', row)
        self.assertIn('correct_answer', row)
        self.assertTrue(row['submission_text'])

    def test_live_page_shows_submission_columns(self):
        response = self.client.get(reverse('support:live'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Посылка')
        self.assertContains(response, 'Ответ')

    def test_stuck_teams_on_game_page(self):
        url = reverse('support:game', kwargs={'game_id': 'live_game'})
        response = self.client.get(url, {'stuck_minutes': 30})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Stuck Team')

    def test_chain_page(self):
        attempt = Attempt.manager.filter(team=self.team, game=self.game).first()
        url = reverse('support:chain', kwargs={'attempt_id': attempt.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ChainTaskState')
        self.assertContains(response, 'chain replay')
        self.assertContains(response, 'Посылка')
        self.assertContains(response, 'Ответ')


class SupportBrowseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        Project.objects.get_or_create(pk='sections', defaults={})
        now = timezone.now()
        cls.main_game = Game.objects.create(
            id='browse_main',
            name='Main Browse',
            author='test',
            start_time=now - timedelta(days=1),
        )
        Project.objects.get_or_create(pk='glowbyte', defaults={})
        cls.project_game = Game.objects.create(
            id='browse_glowbyte',
            name='Glowbyte Browse',
            author='test',
            project_id='glowbyte',
            start_time=now - timedelta(days=1),
        )
        cls.section_game, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Ladder',
                'author': 'test',
                'project_id': 'sections',
                'start_time': now,
            },
        )
        cls.staff = User.objects.create_user('browse_staff', 'browse@example.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='B', last_name='S')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='browse_staff', password='secret'))

    def test_games_browse_groups_by_project(self):
        response = self.client.get(reverse('support:games'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Десяточки')
        self.assertContains(response, 'browse_main')

    def test_sections_dashboard(self):
        response = self.client.get(reverse('support:sections'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Лесенки')

    def test_project_game_page_links_to_project_site_url(self):
        response = self.client.get(reverse('support:game', kwargs={'game_id': 'browse_glowbyte'}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/glowbyte/games/browse_glowbyte/"')

    def test_stats_dashboard(self):
        response = self.client.get(reverse('support:stats'), {'hours': 24})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Посылки')

    def test_actor_feed_pagination(self):
        team = Team.objects.create(name='paginate_team', visible_name='Paginate')
        task_group = TaskGroup.objects.create(label='Paginate TG')
        task = Task.objects.create(task_group=task_group, number='1', text='Q', checker_data='')
        for i in range(55):
            Attempt.manager.create(
                team=team,
                task=task,
                game=self.main_game,
                text='answer{}'.format(i),
                status='Ok',
                points=1,
            )
        url = reverse('support:actor_team', kwargs={'team_name': 'paginate_team'})
        response = self.client.get(url, {'per_page': 20, 'page': 1})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'стр. 1 / 3')
        response2 = self.client.get(url, {'per_page': 20, 'page': 2})
        self.assertEqual(response2.status_code, 200)
        self.assertContains(response2, 'стр. 2 / 3')
