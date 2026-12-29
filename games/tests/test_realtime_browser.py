import json
import re
from datetime import timedelta
from pathlib import Path
from threading import Thread
from unittest import SkipTest, skipUnless
from unittest.mock import patch

from channels.testing import ChannelsLiveServerTestCase
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db import close_old_connections
from django.test import Client, override_settings
from django.utils import timezone

from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.models import (
    CheckerType,
    DailySolveTiming,
    DailySolveTimingSession,
    Game,
    GameTaskGroup,
    HTMLPage,
    Profile,
    Project,
    Task,
    TaskGroup,
    Team,
)

LONG_LADDER = {
    'lengths': [3, 3, 3, 3, 3],
    'hints': ['A ____', '____ C', '____ D', '____ E'],
    'words': ['AAA', 'BBB', 'CCC', 'DDD', 'EEE'],
}


@override_settings(
    TRACK_WS_IDLE_TIMEOUT=0,
    # The live server is another process: only class-level settings reach it.
    # Without an OfflinePlayRule this changes nothing.
    OFFLINE_PLAY_ENABLED=True,
)
@skipUnless(
    getattr(settings, 'INTEROVES_LIVE_BROWSER_TESTS', False),
    'run with --settings=interoves_django.test_live_settings',
)
class RealtimeTwoBrowserTests(ChannelsLiveServerTestCase):
    """Real HTTP + WebSocket convergence in two isolated browser contexts."""

    def start_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - dependency is in requirements.txt
            raise SkipTest('Playwright Python package is not installed') from exc
        self.playwright = sync_playwright().start()
        if not Path(self.playwright.chromium.executable_path).exists():
            self.playwright.stop()
            self.playwright = None
            raise SkipTest('Playwright Chromium is not installed')
        try:
            self.browser = self.playwright.chromium.launch(headless=True)
        except Exception:
            self.playwright.stop()
            self.playwright = None
            raise
        self.browser_contexts = []

    def tearDown(self):
        for context in getattr(self, 'browser_contexts', []):
            context.close()
        browser = getattr(self, 'browser', None)
        if browser is not None:
            browser.close()
        playwright = getattr(self, 'playwright', None)
        if playwright is not None:
            playwright.stop()

    def setUp(self):
        Project.objects.get_or_create(pk='main', defaults={})
        equals, _ = CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')
        raddle, _ = CheckerType.objects.get_or_create(pk='raddle')
        replacements, _ = CheckerType.objects.get_or_create(pk='replacements_lines')
        for name in (
            'Правила Десяточки',
            'Правила турнирного режима',
            'Правила тренировочного режима',
        ):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})

        now = timezone.now()
        self.game = Game.objects.create(
            id='realtime_browser',
            name='Realtime browser',
            author='test',
            is_ready=True,
            is_playable=True,
            is_tournament=False,
            start_time=now - timedelta(hours=2),
            end_time=now - timedelta(hours=1),
        )
        self.pending_game = Game.objects.create(
            id='realtime_browser_pending',
            name='Realtime browser pending',
            author='test',
            is_ready=True,
            is_playable=True,
            # Only a live tournament turns a wrong answer into Pending.
            is_tournament=True,
            is_registrable=False,
            requires_ticket=False,
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=1),
        )
        self.clock_game = Game.objects.create(
            id='realtime_browser_clock',
            name='Realtime browser clock',
            author='test',
            is_ready=True,
            is_playable=True,
            is_tournament=True,
            is_registrable=False,
            requires_ticket=False,
            start_time=now + timedelta(hours=1),
            end_time=now + timedelta(hours=2),
        )
        ordinary_group = TaskGroup.objects.create(label='Browser ordinary')
        raddle_group = TaskGroup.objects.create(label='Browser raddle')
        replacements_group = TaskGroup.objects.create(label='Browser replacements')
        pending_group = TaskGroup.objects.create(label='Browser pending')
        clock_group = TaskGroup.objects.create(label='Browser clock')
        self.daily_game = Game.objects.create(
            id='realtime_browser_daily',
            name='Realtime browser daily timing',
            author='test',
            project_id='main',
            is_ready=True,
            is_playable=True,
            is_tournament=False,
        )
        self.daily_group = TaskGroup.objects.create(label='Browser personal daily timing')
        GameTaskGroup.objects.create(game=self.game, task_group=ordinary_group, number=1)
        GameTaskGroup.objects.create(game=self.game, task_group=raddle_group, number=2)
        GameTaskGroup.objects.create(game=self.game, task_group=replacements_group, number=3)
        GameTaskGroup.objects.create(
            game=self.pending_game, task_group=pending_group, number=1,
        )
        GameTaskGroup.objects.create(game=self.clock_game, task_group=clock_group, number=1)
        GameTaskGroup.objects.create(
            game=self.daily_game, task_group=self.daily_group, number='99001', name='Daily timing',
        )
        with patch('games.realtime.track_compat.track_task_change'):
            self.ordinary_task = Task.objects.create(
                task_group=ordinary_group,
                number='1',
                text='Browser ordinary task',
                answer='RIGHT',
                checker=equals,
                points=1,
            )
            self.raddle_task = Task.objects.create(
                task_group=raddle_group,
                number='1',
                task_type='raddle',
                checker=raddle,
                checker_data=json.dumps(LONG_LADDER),
                answer='AAA\nBBB\nCCC\nDDD\nEEE',
                points=1,
            )
            self.replacements_task = Task.objects.create(
                task_group=replacements_group,
                number='1',
                task_type='replacements_lines',
                text='FOO\nBAR',
                checker=replacements,
                checker_data=json.dumps({'lines': [['FOO'], ['BAR']]}),
                points=2,
            )
            self.pending_task = Task.objects.create(
                task_group=pending_group,
                number='1',
                text='Browser pending task',
                answer='RIGHT',
                checker=equals,
                points=1,
            )
            self.clock_task = Task.objects.create(
                task_group=clock_group,
                number='1',
                text='Browser clock task',
                answer='RIGHT',
                checker=equals,
                points=1,
            )
            self.daily_task = Task.objects.create(
                task_group=self.daily_group,
                number='1',
                text='Browser personal daily task',
                answer='RIGHT',
                checker=equals,
                points=1,
            )

        self.team = Team.objects.create(name='realtime_browser_team')
        self.user_one = User.objects.create_user('browser_one', password='pw')
        self.user_two = User.objects.create_user('browser_two', password='pw')
        self.personal_user = User.objects.create_user('browser_personal', password='pw')
        self.staff = User.objects.create_superuser(
            'browser_staff', 'browser_staff@example.com', 'pw',
        )
        Profile.objects.create(user=self.user_one, team_on=self.team)
        Profile.objects.create(user=self.user_two, team_on=self.team)
        Profile.objects.create(user=self.personal_user)
        Profile.objects.create(user=self.staff)
        support_group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        support_group.user_set.add(self.staff)
        self.session_ids = {}
        for user in (self.user_one, self.user_two, self.personal_user, self.staff):
            client = Client()
            client.force_login(user)
            if user == self.personal_user:
                session = client.session
                session['play_mode_main'] = 'personal'
                session.save()
            self.session_ids[user.pk] = client.cookies[settings.SESSION_COOKIE_NAME].value
        self.start_browser()

    def browser_page_for(self, user, session_id=None):
        context = self.browser.new_context()
        self.browser_contexts.append(context)
        context.add_init_script(
            "window.__interovesDocumentId = String(Date.now()) + ':' + String(Math.random());"
            "try { localStorage.setItem('interoves_repl_line_confirm_skip', '1'); } catch (e) {}"
        )
        context.add_cookies([{
            'name': settings.SESSION_COOKIE_NAME,
            'value': session_id or self.session_ids[user.pk],
            'url': self.live_server_url,
        }])
        page = context.new_page()
        page.track_synced = False

        def watch_socket(ws):
            def on_frame(payload):
                text = payload if isinstance(payload, str) else payload.decode('utf-8', 'ignore')
                if '"track.synced"' in text:
                    page.track_synced = True
            ws.on('framereceived', on_frame)

        page.on('websocket', watch_socket)

        # Wait for the track socket so each test exercises the live path, not
        # the reconcile after the first sync (covered by the
        # *_before_socket_connects_* tests). Boundary tests pass
        # wait_track=False: their page reloads by itself.
        raw_goto = page.goto

        def goto(*args, wait_track=True, **kwargs):
            page.track_synced = False
            response = raw_goto(*args, **kwargs)
            if wait_track and page.evaluate("!!document.body.getAttribute('data-track-game-id')"):
                self.wait_track_synced(page)
            return response

        page.goto = goto
        return page

    def wait_track_synced(self, *pages):
        """Wait until each page's track socket finished its first sync."""
        for page in pages:
            for _ in range(100):
                if page.track_synced:
                    break
                page.wait_for_timeout(100)
            self.assertTrue(page.track_synced, 'track socket never synced')

    def daily_timing_counts(self):
        """Read timing state from a sync DB thread while Playwright is active."""
        result = {}
        errors = []

        def read_timing():
            close_old_connections()
            try:
                timing = DailySolveTiming.objects.filter(
                    game=self.daily_game,
                    task_group=self.daily_group,
                    user=self.personal_user,
                ).first()
                if timing is None:
                    result['timing'] = None
                    return
                result['timing'] = {
                    'user_id': timing.user_id,
                    'team_id': timing.team_id,
                    'active_sessions_count': timing.active_sessions_count,
                    'running': timing.sessions.filter(
                        status=DailySolveTimingSession.STATUS_RUNNING,
                    ).count(),
                    'paused': timing.sessions.filter(
                        status=DailySolveTimingSession.STATUS_PAUSED,
                    ).count(),
                }
            except Exception as exc:  # pragma: no cover - surfaced in the test thread
                errors.append(exc)
            finally:
                close_old_connections()

        thread = Thread(target=read_timing)
        thread.start()
        thread.join()
        if errors:
            raise errors[0]
        return result.get('timing')

    def move_clock_game_boundary_near_now(self, boundary):
        """Move a clock boundary after Playwright starts, using a sync-safe DB thread."""
        clock_now = timezone.now()
        errors = []

        if boundary == 'start':
            start_time = clock_now + timedelta(seconds=6)
            end_time = clock_now + timedelta(hours=1)
        elif boundary == 'end':
            start_time = clock_now - timedelta(hours=1)
            end_time = clock_now + timedelta(seconds=6)
        else:  # pragma: no cover - test helper contract
            raise ValueError('Unsupported clock boundary')

        def update_clock_game():
            close_old_connections()
            try:
                Game.objects.filter(pk=self.clock_game.pk).update(
                    start_time=start_time,
                    end_time=end_time,
                )
            except Exception as exc:  # pragma: no cover - surfaced in the test thread
                errors.append(exc)
            finally:
                close_old_connections()

        thread = Thread(target=update_clock_game)
        thread.start()
        thread.join()
        if errors:
            raise errors[0]

    def open_pending_attempt(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.pending_game.pk}/1/'
        second.goto(url)
        first.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')

        first.locator(
            f'form.new-attempt-form[data-task-id="{self.pending_task.pk}"] input[name="text"]'
        ).fill('WRONG')
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.pending_task.pk}"] button[type="submit"]'
        ).click()
        for page in (first, second):
            expect(page.locator(
                f'#new-task-{self.pending_task.pk} [data-attempt-mark="pending"]'
            )).to_have_count(1, timeout=10_000)
        return first, second, first_document_id, second_document_id

    def test_teammate_solves_ordinary_task_without_reload(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        second.goto(url)
        first.goto(url)
        second_document_id = second.evaluate('window.__interovesDocumentId')

        second_card = second.locator(f'#new-task-{self.ordinary_task.pk}')
        expect(second_card).to_have_attribute('data-solved', '0')
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] input[name="text"]'
        ).fill('RIGHT')
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] button[type="submit"]'
        ).click()

        expect(first.locator(f'#new-task-{self.ordinary_task.pk}')).to_have_attribute(
            'data-solved', '1', timeout=10_000,
        )
        expect(second_card).to_have_attribute('data-solved', '1', timeout=10_000)
        self.assertEqual(
            second.evaluate('window.__interovesDocumentId'),
            second_document_id,
        )

    def test_teammate_solve_before_socket_connects_still_shows(self):
        """An event between the server render and the first track.sync is not lost.

        The second page's track script is held back, so the teammate's solve
        lands after that page was rendered but before its socket subscribed.
        """
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        first.goto(url)

        # Hold the script until the teammate has solved; sleeping in the
        # handler would block Playwright's dispatcher for both pages.
        held = []

        def hold_track_script(route):
            held.append(route)

        second.route('**/js/track_ws.js*', hold_track_script)
        second.goto(url, wait_track=False, wait_until='commit')
        second.wait_for_selector(f'#new-task-{self.ordinary_task.pk}', state='attached')
        second_document_id = second.evaluate('window.__interovesDocumentId')
        second_card = second.locator(f'#new-task-{self.ordinary_task.pk}')
        self.assertEqual(second_card.get_attribute('data-solved'), '0')

        form = f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"]'
        first.locator(f'{form} input[name="text"]').fill('RIGHT')
        first.locator(f'{form} button[type="submit"]').click()
        expect(first.locator(f'#new-task-{self.ordinary_task.pk}')).to_have_attribute(
            'data-solved', '1', timeout=10_000,
        )
        self.assertFalse(second.track_synced)
        self.assertEqual(len(held), 1)
        held[0].continue_()

        expect(second_card).to_have_attribute('data-solved', '1', timeout=15_000)
        self.assertEqual(
            second.evaluate('window.__interovesDocumentId'),
            second_document_id,
        )

    def test_ordinary_answer_field_keeps_focus_across_card_redraws(self):
        """The mobile keyboard stays up: a redrawn card refocuses its field."""
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        second.goto(url)
        first.goto(url)
        field_selector = (
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] input[name="text"]'
        )
        attempts_selector = f'#prop-attempts-{self.ordinary_task.pk} [data-attempt-id]'

        draft = second.locator(field_selector)
        draft.click()
        draft.type('DRAF')
        draft.press('ArrowLeft')

        # Own wrong answer by Enter: the card is redrawn, the field keeps text and focus.
        own = first.locator(field_selector)
        own.fill('WRONG')
        own.press('Enter')
        expect(first.locator(attempts_selector)).to_have_count(1, timeout=10_000)
        expect(own).to_have_value('WRONG')
        expect(own).to_be_focused()

        # A teammate's attempt redraws the card under a player who is typing.
        expect(second.locator(attempts_selector)).to_have_count(1, timeout=10_000)
        expect(draft).to_have_value('DRAF')
        expect(draft).to_be_focused()
        self.assertEqual(draft.evaluate('el => el.selectionStart'), 3)

    def test_simultaneous_same_answer_converges_to_one_attempt(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        first.goto(url)
        second.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')
        selector = (
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"]'
        )
        first.locator(f'{selector} input[name="text"]').fill('RIGHT')
        second.locator(f'{selector} input[name="text"]').fill('RIGHT')

        target_ms = first.evaluate('Date.now() + 1000')
        submit_at = """({selector, target}) => {
            const form = document.querySelector(selector);
            setTimeout(() => form.requestSubmit(), Math.max(0, target - Date.now()));
        }"""
        first.evaluate(submit_at, {'selector': selector, 'target': target_ms})
        second.evaluate(submit_at, {'selector': selector, 'target': target_ms})

        for page in (first, second):
            card = page.locator(f'#new-task-{self.ordinary_task.pk}')
            expect(card).to_have_attribute('data-solved', '1', timeout=12_000)
            expect(card.locator('.new-attempts__row')).to_have_count(1)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_visible_team_rename_keeps_open_socket_subscription(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        first.goto(url)
        second.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')

        team_page = first.context.new_page()
        team_page.goto(f'{self.live_server_url}/team/')
        team_page.locator('[data-team-rename-open]').click()
        team_page.locator('form[data-team-rename-form] input[name="visible_name"]').fill(
            'Renamed browser team'
        )
        team_page.locator('form[data-team-rename-form] button[type="submit"]').click()
        expect(team_page.get_by_text('Renamed browser team', exact=True).first).to_be_visible()

        second.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] input[name="text"]'
        ).fill('RIGHT')
        second.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] button[type="submit"]'
        ).click()
        for page in (first, second):
            expect(page.locator(f'#new-task-{self.ordinary_task.pk}')).to_have_attribute(
                'data-solved', '1', timeout=10_000,
            )
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_task_edit_and_recheck_update_both_open_team_pages(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        first.goto(url)
        second.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')

        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] input[name="text"]'
        ).fill('FIXED')
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] button[type="submit"]'
        ).click()
        for page in (first, second):
            expect(page.locator(
                f'#new-task-{self.ordinary_task.pk} [data-attempt-mark="wrong"]'
            )).to_have_count(1, timeout=10_000)

        staff = self.browser_page_for(self.staff)
        staff.goto(
            f'{self.live_server_url}/admin/games/task/{self.ordinary_task.pk}/change/'
        )
        staff.locator('#id_text').fill('Browser corrected task text')
        staff.locator('#id_answer').fill('FIXED')
        staff.locator('input[name="_save"]').click()

        for page in (first, second):
            expect(page.locator(f'#new-task-{self.ordinary_task.pk}')).to_contain_text(
                'Browser corrected task text', timeout=10_000,
            )

        staff.goto(f'{self.live_server_url}/support/actor/team/{self.team.pk}/')
        staff.locator(
            'form:has(input[name="action"][value="recheck"]) button[type="submit"]'
        ).first.click()

        for page in (first, second):
            card = page.locator(f'#new-task-{self.ordinary_task.pk}')
            expect(card).to_have_attribute('data-solved', '1', timeout=10_000)
            expect(card.locator('[data-attempt-mark="ok"]')).to_have_count(1)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_reconnect_snapshot_repairs_attempt_missed_while_offline(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/1/'
        second.goto(url)
        first.goto(url)
        second_document_id = second.evaluate('window.__interovesDocumentId')
        second_card = second.locator(f'#new-task-{self.ordinary_task.pk}')
        expect(second_card).to_have_attribute('data-solved', '0')

        second.context.set_offline(True)
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] input[name="text"]'
        ).fill('RIGHT')
        first.locator(
            f'form.new-attempt-form[data-task-id="{self.ordinary_task.pk}"] button[type="submit"]'
        ).click()
        expect(first.locator(f'#new-task-{self.ordinary_task.pk}')).to_have_attribute(
            'data-solved', '1', timeout=10_000,
        )
        expect(second_card).to_have_attribute('data-solved', '0')

        second.context.set_offline(False)
        expect(second_card).to_have_attribute('data-solved', '1', timeout=15_000)
        self.assertEqual(
            second.evaluate('window.__interovesDocumentId'),
            second_document_id,
        )

    def _salad_task(self, words=('ABCD', 'IJKL')):
        """Add a salad as group 4, from a sync DB thread while Playwright is active."""
        from games.puzzles.salad.rules import serialize_task_data

        errors = []

        def create():
            close_old_connections()
            try:
                checker, _ = CheckerType.objects.get_or_create(pk='word_salad')
                group = TaskGroup.objects.create(label='Browser salad')
                GameTaskGroup.objects.create(game=self.game, task_group=group, number=4)
                with patch('games.realtime.track_compat.track_task_change'):
                    Task.objects.create(
                        task_group=group,
                        number='1',
                        task_type='word_salad',
                        checker=checker,
                        checker_data=serialize_task_data(
                            'A B C D\nH G F E\nI J K L\nP O N M', list(words),
                        ),
                        points=1,
                    )
            except Exception as exc:  # pragma: no cover - surfaced in the test thread
                errors.append(exc)
            finally:
                close_old_connections()

        thread = Thread(target=create)
        thread.start()
        thread.join()
        if errors:
            raise errors[0]

    @staticmethod
    def _salad_cell_center(page, index):
        cell = page.locator(f'[data-word-salad-root] [data-index="{index}"]')
        cell.wait_for(state='visible')
        box = cell.bounding_box()
        return box['x'] + box['width'] / 2, box['y'] + box['height'] / 2

    def test_word_salad_trace_survives_a_teammates_find(self):
        """A teammate's find pushes a fresh card. It must wait until the
        finger is lifted: swapped in mid-trace, it detached the board under
        the finger and the half-traced word vanished."""
        from playwright.sync_api import expect

        self._salad_task()
        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/4/'
        first.goto(url)
        second.goto(url)

        # The second player starts tracing A-B and keeps the button down.
        second.mouse.move(*self._salad_cell_center(second, 0))
        second.mouse.down()
        second.mouse.move(*self._salad_cell_center(second, 1), steps=5)
        selected = second.locator('[data-word-salad-root] .new-word-salad__cell.is-selected')
        expect(selected).to_have_count(2)

        # The first player traces I-J-K-L, which the server credits.
        first.mouse.move(*self._salad_cell_center(first, 8))
        first.mouse.down()
        for index in (9, 10, 11):
            first.mouse.move(*self._salad_cell_center(first, index), steps=5)
        first.mouse.up()
        solved = '[data-word-salad-root] .new-word-salad__word.is-solved[data-word-normalized="{}"]'
        expect(first.locator(solved.format('IJKL'))).to_have_count(1, timeout=10_000)

        # The push reached the second page; its board is still the one being traced.
        second.wait_for_timeout(1500)
        expect(selected).to_have_count(2)
        expect(second.locator(solved.format('IJKL'))).to_have_count(0)

        second.mouse.move(*self._salad_cell_center(second, 2), steps=5)
        second.mouse.move(*self._salad_cell_center(second, 3), steps=5)
        second.mouse.up()
        expect(second.locator(solved.format('ABCD'))).to_have_count(1, timeout=10_000)
        expect(second.locator(solved.format('IJKL'))).to_have_count(1, timeout=10_000)

    def _instant_salad_solve_reaches_server(self, init_script, reload_first=False):
        """Trace IJKL on an instant-verdict salad page broken by init_script:
        the word must reach the server and no hint may stay locked."""
        from playwright.sync_api import expect

        from games.models import Attempt
        from games.models.offline import OfflinePlayRule

        self._salad_task()

        def setup():
            close_old_connections()
            try:
                OfflinePlayRule.objects.create(
                    task_type='word_salad', instant_verdict=True, rollout_percent=100,
                )
            finally:
                close_old_connections()

        thread = Thread(target=setup)
        thread.start()
        thread.join()

        page = self.browser_page_for(self.personal_user)
        page.context.add_init_script(init_script)
        page.goto(f'{self.live_server_url}/games/{self.game.pk}/4/')
        expect(page.locator('[data-word-salad-root][data-instant-verdict="1"]')).to_have_count(1)

        page.mouse.move(*self._salad_cell_center(page, 8))
        page.mouse.down()
        for index in (9, 10, 11):
            page.mouse.move(*self._salad_cell_center(page, index), steps=5)
        page.mouse.up()
        if reload_first:
            page.reload()

        solved = page.locator(
            '[data-word-salad-root] .new-word-salad__word.is-solved[data-word-normalized="IJKL"]'
        )
        expect(solved).to_have_count(1, timeout=10_000)
        expect(page.locator('[data-word-salad-root].is-syncing')).to_have_count(0, timeout=10_000)
        expect(page.locator('.new-word-salad__hint-btn:disabled')).to_have_count(0)

        credited = []

        def read():
            close_old_connections()
            try:
                credited.extend(
                    Attempt.manager.filter(
                        task__task_type='word_salad', user=self.personal_user,
                        status__in=('Ok', 'Partial'),
                    ).values_list('text', flat=True)
                )
            finally:
                close_old_connections()

        thread = Thread(target=read)
        thread.start()
        thread.join()
        self.assertEqual(len(credited), 1)
        self.assertIn('[8, 9, 10, 11]', credited[0])

    def test_word_salad_card_during_found_hold_leaves_no_selection(self):
        """A server card that lands while a found word is held on screen (the
        socket's first reconcile on a phone often arrives right then): the
        new board took the solved path for a half-built word and kept it
        selected, so the next word was traced on top of it."""
        from playwright.sync_api import expect

        from games.models.offline import OfflinePlayRule

        # LKJIP keeps IJKL's letters on the board once IJKL is found.
        self._salad_task(words=('ABCD', 'IJKL', 'LKJIP'))

        def setup():
            close_old_connections()
            try:
                OfflinePlayRule.objects.create(
                    task_type='word_salad', instant_verdict=True, rollout_percent=100,
                )
            finally:
                close_old_connections()

        thread = Thread(target=setup)
        thread.start()
        thread.join()

        page = self.browser_page_for(self.personal_user)
        page.goto(f'{self.live_server_url}/games/{self.game.pk}/4/')
        root = page.locator('[data-word-salad-root][data-instant-verdict="1"]')
        expect(root).to_have_count(1)
        task_id = root.get_attribute('data-task-id')
        # The card as the server renders it before it hears of the word.
        card = page.evaluate(
            "id => document.getElementById('new-task-' + id).outerHTML", task_id,
        )

        page.mouse.move(*self._salad_cell_center(page, 8))
        page.mouse.down()
        for index in (9, 10, 11):
            page.mouse.move(*self._salad_cell_center(page, index), steps=5)
        page.mouse.up()
        expect(page.locator('[data-word-salad-root].is-found')).to_have_count(1)
        page.evaluate(
            "([id, html]) => { var m = {}; m[id] = html;"
            " window.applyNewUiTaskHtml(m, {remote: true}); }",
            [task_id, card],
        )

        solved = page.locator(
            '[data-word-salad-root] .new-word-salad__word.is-solved[data-word-normalized="IJKL"]'
        )
        expect(solved).to_have_count(1, timeout=10_000)
        expect(page.locator('[data-word-salad-root].is-syncing')).to_have_count(0, timeout=10_000)
        page.wait_for_timeout(500)
        expect(page.locator('[data-word-salad-root] .new-word-salad__cell.is-selected')).to_have_count(0)
        expect(page.locator('[data-word-salad-root] [data-word-salad-current]')).to_have_text('')

    def test_word_salad_instant_solve_with_unwritable_queue_reaches_server(self):
        """A localStorage that refuses the salad queue: the word was solved
        only on the page, never sent, and every hint stayed "syncing"."""
        self._instant_salad_solve_reaches_server(
            "var setItem = Storage.prototype.setItem;"
            "Storage.prototype.setItem = function (key, value) {"
            "  if (String(key).indexOf('salad-outbox') >= 0) {"
            "    throw new DOMException('full', 'QuotaExceededError');"
            "  }"
            "  return setItem.call(this, key, value);"
            "};"
        )

    def test_word_salad_instant_solve_with_stuck_offline_flag_reaches_server(self):
        """2026-11-16: Chrome kept navigator.onLine at false on a working
        network; the queue never sent a word, even after a reload, and every
        hint stayed disabled as "syncing"."""
        self._instant_salad_solve_reaches_server(
            "Object.defineProperty(Navigator.prototype, 'onLine', {"
            "  get: function () { return false; }, configurable: true"
            "});",
            reload_first=True,
        )

    def test_raddle_offline_queue_ignores_stuck_offline_flag(self):
        """2026-11-16: with navigator.onLine stuck at false on a working
        network the ladder page never asked for its offline pack and its
        queue never sent. The flag must not stop either."""
        from playwright.sync_api import expect

        from games.models import Attempt
        from games.models.offline import OfflinePlayRule

        def setup():
            close_old_connections()
            try:
                OfflinePlayRule.objects.create(
                    task_type='raddle', instant_verdict=True, offline_attempts=True,
                    rollout_percent=100,
                )
            finally:
                close_old_connections()

        thread = Thread(target=setup)
        thread.start()
        thread.join()

        page = self.browser_page_for(self.personal_user)
        page.context.add_init_script(
            "Object.defineProperty(Navigator.prototype, 'onLine', {"
            "  get: function () { return false; }, configurable: true"
            "});"
        )
        with page.expect_response(
            lambda response: '/raddle_offline_pack/' in response.url, timeout=10_000,
        ) as pack:
            page.goto(f'{self.live_server_url}/games/{self.game.pk}/2/')
        self.assertEqual(pack.value.json().get('status'), 'ok')
        # The pack is in: the next word is played from it, through the queue.
        page.wait_for_function(
            "Object.keys(localStorage).some(function (key) {"
            "  return (localStorage.getItem(key) || '').indexOf('\"pack\"') >= 0; })",
            timeout=10_000,
        )

        page.locator(
            '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row]) '
            'input.new-raddle-input:not([data-raddle-pin-proxy])'
        ).fill('BBB')
        expect(page.locator(
            '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row])'
        )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)

        credited = []

        def read():
            close_old_connections()
            try:
                credited.extend(
                    Attempt.manager.filter(task=self.raddle_task, user=self.personal_user)
                    .values_list('text', flat=True)
                )
            finally:
                close_old_connections()

        for _ in range(20):
            thread = Thread(target=read)
            thread.start()
            thread.join()
            if credited:
                break
            page.wait_for_timeout(500)
        self.assertEqual(len(credited), 1)
        self.assertIn('BBB', credited[0])
        expect(page.locator('.new-raddle-offline-note')).to_have_count(0)

    def test_raddle_restored_progress_keeps_page_handlers(self):
        """2026-12-28: a reload that restored the kept offline progress threw
        (applyNewUiTaskHtml read a value set further down the file), and
        every handler bound after that point was gone: a click on the bottom
        word left the top pair highlighted and its clues untouched."""
        from playwright.sync_api import expect

        from games.models.offline import OfflinePlayRule

        def setup():
            close_old_connections()
            try:
                OfflinePlayRule.objects.create(
                    task_type='raddle', instant_verdict=True, offline_attempts=True,
                    rollout_percent=100,
                )
            finally:
                close_old_connections()

        thread = Thread(target=setup)
        thread.start()
        thread.join()

        page = self.browser_page_for(self.personal_user)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        # The move stays in the queue, so the reload has progress to restore.
        page.route('**/send_attempt/**', lambda route: route.abort())
        url = f'{self.live_server_url}/games/{self.game.pk}/2/'
        page.goto(url)
        page.wait_for_function(
            "Object.keys(localStorage).some(function (key) {"
            "  return (localStorage.getItem(key) || '').indexOf('\"pack\"') >= 0; })",
            timeout=10_000,
        )

        def row(index):
            return page.locator(
                '.new-raddle-ladder .new-raddle-row[data-word-index="{}"]'
                ':not([data-raddle-pin-row])'.format(index)
            )

        row(1).locator('input.new-raddle-input').fill('BBB')
        expect(row(1)).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)

        page.reload()
        expect(row(1)).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
        expect(page.locator('.new-raddle-task[data-offline-assembled]')).to_have_count(1)
        row(3).locator('input.new-raddle-input').click()
        expect(row(3)).to_have_class(re.compile(r'.*new-raddle-row--focus.*'))
        expect(row(2)).not_to_have_class(re.compile(r'.*new-raddle-row--focus.*'))
        self.assertEqual(errors, [])

    def test_raddle_remote_advance_preserves_active_draft_and_focus(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/2/'
        second.goto(url)
        first.goto(url)
        second_document_id = second.evaluate('window.__interovesDocumentId')

        draft = second.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input[data-raddle-draft="1"]'
        )
        expect(draft).to_be_visible()
        draft.click()
        draft.type('CCC')
        expect(draft).to_have_value('CCC')

        first.locator(
            '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row]) '
            'input.new-raddle-input:not([data-raddle-pin-proxy])'
        ).fill('BBB')
        expect(first.locator(
            '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row])'
        )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)

        promoted = second.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input.new-raddle-input:not([data-raddle-pin-proxy])'
        )
        expect(second.locator(
            '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row])'
        )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
        expect(promoted).to_have_value('CCC')
        expect(promoted).to_be_focused()
        self.assertEqual(
            second.evaluate('window.__interovesDocumentId'),
            second_document_id,
        )

    def test_raddle_zoom_mid_advance_keeps_focus_on_next_word(self):
        """A phone in desktop-site mode zooms to the field while the card is
        redrawn twice (own response, then its WebSocket echo). The zoom must
        not end the input session, or the echo drops focus and the keyboard."""
        from playwright.sync_api import expect

        context = self.browser.new_context(
            viewport={'width': 980, 'height': 1900}, has_touch=True,
        )
        self.browser_contexts.append(context)
        context.add_cookies([{
            'name': settings.SESSION_COOKIE_NAME,
            'value': self.session_ids[self.personal_user.pk],
            'url': self.live_server_url,
        }])
        page = context.new_page()
        page.goto(f'{self.live_server_url}/games/{self.game.pk}/2/')
        cdp = context.new_cdp_session(page)

        def real_input(index):
            return page.locator(
                f'.new-raddle-row[data-word-index="{index}"]:not([data-raddle-pin-row]) '
                'input.new-raddle-input:not([data-raddle-pin-proxy])'
            )

        real_input(1).tap()
        for index, word, scale in ((1, 'BBB', 1.6), (2, 'CCC', 1.0)):
            page.keyboard.type(word, delay=40)
            cdp.send('Emulation.setPageScaleFactor', {'pageScaleFactor': scale})
            expect(page.locator(
                f'.new-raddle-row[data-word-index="{index}"]:not([data-raddle-pin-row])'
            )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
            # Past the echo redraw of this word.
            page.wait_for_timeout(1000)
            expect(real_input(index + 1)).to_be_focused()

    def test_raddle_draft_and_clue_mark_sync_to_teammate(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/2/'
        second.goto(url)
        first.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')

        draft = second.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input[data-raddle-draft="1"]'
        )
        expect(draft).to_be_visible()
        draft.click()
        draft.type('CCC')
        expect(first.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input.new-raddle-input:not([data-raddle-pin-proxy])'
        )).to_have_value('CCC', timeout=10_000)

        mark = first.locator('.new-raddle-clues__section--unused .new-raddle-clue__mark').first
        expect(mark).to_be_visible()
        mark.click()
        expect(second.locator(
            '.new-raddle-clues__section--unused .new-raddle-clue--struck'
        )).to_have_count(1, timeout=10_000)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_raddle_draft_and_clue_mark_before_socket_connects_still_show(self):
        """Raddle draft and clue mark made before the observer's socket synced."""
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/2/'
        second.goto(url)

        held = []

        def hold_track_script(route):
            held.append(route)

        first.route('**/js/track_ws.js*', hold_track_script)
        first.goto(url, wait_track=False, wait_until='commit')
        first.wait_for_selector('.new-raddle-clues__section--unused', state='attached')
        first_document_id = first.evaluate('window.__interovesDocumentId')

        draft = second.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input[data-raddle-draft="1"]'
        )
        draft.click()
        draft.type('CCC')
        second.locator('.new-raddle-clues__section--unused .new-raddle-clue__mark').first.click()
        expect(second.locator(
            '.new-raddle-clues__section--unused .new-raddle-clue--struck'
        )).to_have_count(1)
        # Let the debounced draft/mark posts reach the server.
        second.wait_for_timeout(1500)
        self.assertFalse(first.track_synced)
        self.assertEqual(len(held), 1)
        held[0].continue_()

        expect(first.locator(
            '.new-raddle-row[data-word-index="2"]:not([data-raddle-pin-row]) '
            'input.new-raddle-input:not([data-raddle-pin-proxy])'
        )).to_have_value('CCC', timeout=15_000)
        expect(first.locator(
            '.new-raddle-clues__section--unused .new-raddle-clue--struck'
        )).to_have_count(1, timeout=15_000)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)

    def test_raddle_in_flight_submit_survives_teammate_live_update(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/2/'
        second.goto(url)
        first.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')
        held = []

        def hold_second_submit(route):
            if route.request.method == 'POST' and '/send_attempt/' in route.request.url:
                held.append(route)
                return
            route.continue_()

        # Catch-all: Playwright glob `**/send_attempt/**` misses the relative
        # `/send_attempt/<id>/` fetch used by raddle auto-submit.
        second.route('**/*', hold_second_submit)
        try:
            second.locator(
                '.new-raddle-row[data-word-index="3"]:not([data-raddle-pin-row]) '
                'input.new-raddle-input:not([data-raddle-pin-proxy])'
            ).fill('DDD')
            for _ in range(50):
                if held:
                    break
                second.wait_for_timeout(100)
            self.assertTrue(held, 'second player auto-submit was not intercepted')
            first.locator(
                '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row]) '
                'input.new-raddle-input:not([data-raddle-pin-proxy])'
            ).fill('BBB')
            expect(first.locator(
                '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row])'
            )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
            expect(second.locator(
                '.new-raddle-row[data-word-index="1"]:not([data-raddle-pin-row])'
            )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
            self.assertTrue(held)
            for route in held:
                route.continue_()
            expect(second.locator(
                '.new-raddle-row[data-word-index="3"]:not([data-raddle-pin-row])'
            )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
            expect(first.locator(
                '.new-raddle-row[data-word-index="3"]:not([data-raddle-pin-row])'
            )).to_have_class(re.compile(r'.*new-raddle-row--solved.*'), timeout=10_000)
            for page in (first, second):
                expect(page.get_by_text('Ошибка сети')).to_have_count(0)
        finally:
            for route in held:
                try:
                    route.continue_()
                except Exception:
                    pass
            second.unroute('**/*')
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def update_replacements_task(self, **fields):
        """Change the replacements task from a thread: Playwright owns this one's event loop."""
        errors = []

        def update():
            close_old_connections()
            try:
                Task.objects.filter(pk=self.replacements_task.pk).update(**fields)
            except Exception as exc:  # pragma: no cover - surfaced in the test thread
                errors.append(exc)
            finally:
                close_old_connections()

        thread = Thread(target=update)
        thread.start()
        thread.join()
        if errors:
            raise errors[0]

    def test_replacements_hovering_a_slot_highlights_the_same_word(self):
        from playwright.sync_api import expect

        self.update_replacements_task(
            text='FOO and BAR\nFOO',
            checker_data=json.dumps({'lines': [['ONE', 'TWO'], ['ONE']]}),
        )
        page = self.browser_page_for(self.user_one)
        page.goto(f'{self.live_server_url}/games/{self.game.pk}/3/')
        card = f'#new-task-{self.replacements_task.pk}'
        slots = page.locator(f'{card} [data-repl-slot-key]')
        foo_chip = page.locator(f'{card} .repl-chip[data-word-key="FOO"]')

        def highlighted():
            return slots.evaluate_all(
                "els => els.map(el => el.classList.contains('is-highlighted'))"
            )

        page.locator(f'{card} [data-repl-slot-key="1:0"]').hover()
        expect(foo_chip).to_have_class(re.compile(r'.*is-highlighted.*'))
        self.assertEqual(highlighted(), [True, False, True])

        page.locator(f'{card} .new-replacements-mode-bar').hover()
        expect(foo_chip).not_to_have_class(re.compile(r'.*is-highlighted.*'))
        self.assertEqual(highlighted(), [False, False, False])

        # Keyboard focus highlights too.
        page.locator(f'{card} [data-repl-slot-key="0:1"]').focus()
        expect(page.locator(f'{card} [data-repl-slot-key="0:1"]')).to_have_class(
            re.compile(r'.*is-highlighted.*'),
        )
        self.assertEqual(highlighted(), [False, True, False])

    @staticmethod
    def fill_replacement(page, row, value):
        page.locator(f'{row} button[data-repl-slot]').first.click()
        editor_input = page.locator('.repl-editor input[data-repl-editor-input]')
        editor_input.fill(value)
        editor_input.press('Enter')

    def test_replacements_guess_reaches_teammate_without_reload(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        first.goto(url)
        second.goto(url)
        second_document_id = second.evaluate('window.__interovesDocumentId')
        card = f'#new-task-{self.replacements_task.pk}'
        first_row = f'{card} tr.new-replacements-row[data-line-index="0"]'

        self.fill_replacement(first, first_row, 'guess')
        expect(second.locator(
            f'{first_row} button[data-repl-slot] .unsubmitted-replacement'
        )).to_have_text('guess', timeout=10_000)
        expect(second.locator(f'{card} .repl-chip__guess')).to_have_text('GUESS')
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_replacements_failed_save_is_retried(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        first.goto(url)
        second.goto(url)
        card = f'#new-task-{self.replacements_task.pk}'
        first_row = f'{card} tr.new-replacements-row[data-line-index="0"]'
        failed = []

        def fail_first_save(route):
            if '/send_replacements_ui/' in route.request.url and not failed:
                failed.append(route.request.url)
                route.abort()
                return
            route.continue_()

        first.route('**/*', fail_first_save)
        try:
            self.fill_replacement(first, first_row, 'guess')
            expect(first.locator(f'{card} [data-repl-fill-msg]')).to_contain_text(
                'Пробуем ещё раз', timeout=10_000,
            )
            # The retry reaches the server and the teammate, and clears the error.
            expect(second.locator(
                f'{first_row} button[data-repl-slot] .unsubmitted-replacement'
            )).to_have_text('guess', timeout=10_000)
            expect(first.locator(f'{card} [data-repl-fill-msg]')).to_be_hidden()
        finally:
            first.unroute('**/*')
        self.assertEqual(len(failed), 1)

    def test_replacements_line_paste_fills_every_slot(self):
        from playwright.sync_api import expect

        self.update_replacements_task(
            text='FOO and BAR\nBAZ',
            checker_data=json.dumps({'lines': [['ONE', 'TWO'], ['X']]}),
        )
        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        first.goto(url)
        second.goto(url)
        card = f'#new-task-{self.replacements_task.pk}'
        row = f'{card} tr.new-replacements-row[data-line-index="0"]'
        editor_input = first.locator('.repl-editor input[data-repl-editor-input]')

        def paste(text):
            editor_input.evaluate(
                """(input, text) => {
                    const data = new DataTransfer();
                    data.setData('text/plain', text);
                    input.dispatchEvent(new ClipboardEvent('paste', {
                        clipboardData: data, bubbles: true, cancelable: true,
                    }));
                }""",
                text,
            )

        def guesses(page):
            return page.locator(f'{row} button[data-repl-slot]').evaluate_all(
                "els => els.map(el => (el.querySelector('.unsubmitted-replacement') || {}).textContent || '')"
            )

        # A plain phrase stays one slot's guess: the editor keeps it.
        first.locator(f'{row} button[data-repl-slot]').first.click()
        paste('BLACK HOLE')
        expect(first.locator('.repl-editor')).to_be_visible()
        first.keyboard.press('Escape')
        self.assertEqual(guesses(first), ['', ''])

        first.locator(f'{row} button[data-repl-slot]').nth(1).click()
        paste('one\ttwo')
        expect(first.locator('.repl-editor')).to_be_hidden()
        expect(second.locator(f'{row} button[data-repl-slot] .unsubmitted-replacement')).to_have_count(
            2, timeout=10_000,
        )
        self.assertEqual(guesses(second), ['one', 'two'])

        # The restored line with its fixed words works too.
        first.locator(f'{row} button[data-repl-slot]').first.click()
        paste('uno and dos')
        expect(first.locator('.repl-editor')).to_be_hidden()
        expect(first.locator(f'{row} button[data-repl-slot] .unsubmitted-replacement').first).to_have_text('uno')
        self.assertEqual(guesses(first), ['uno', 'dos'])

    def test_replacements_line_fields_follow_teammate_guesses(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        first.goto(url)
        second.goto(url)
        card = f'#new-task-{self.replacements_task.pk}'
        first_row = f'{card} tr.new-replacements-row[data-line-index="0"]'
        second_row = f'{card} tr.new-replacements-row[data-line-index="1"]'
        first.locator(f'{card} [data-repl-mode-btn="lines"]').click()
        first_field = first.locator(f'{first_row} [data-line-paste]')
        second_field = first.locator(f'{second_row} [data-line-paste]')

        # A teammate's word shows up in the «по строкам» field.
        self.fill_replacement(second, first_row, 'theirs')
        expect(first_field).to_have_value('theirs', timeout=10_000)

        # A line typed and not applied yet is not replaced by a teammate's word.
        second_field.fill('mine')
        self.fill_replacement(second, second_row, 'other')
        expect(first.locator(
            f'{second_row} button[data-repl-slot] .unsubmitted-replacement'
        )).to_have_text('other', timeout=10_000)
        expect(second_field).to_have_value('mine')

        # «Подставить» applies it for both players.
        first.locator(f'{second_row} [data-repl-fill-line]').click()
        expect(second.locator(
            f'{second_row} button[data-repl-slot] .unsubmitted-replacement'
        )).to_have_text('mine', timeout=10_000)
        expect(second_field).to_have_value('mine')

        # «Весь текст» mirrors the shared guesses too.
        first.locator(f'{card} [data-repl-mode-btn="whole"]').click()
        expect(first.locator(f'{card} .new-replacements-whole__textarea')).to_have_value('theirs\nmine')

    def test_replacements_editor_closes_when_tabbing_out(self):
        from playwright.sync_api import expect

        page = self.browser_page_for(self.user_one)
        page.goto(f'{self.live_server_url}/games/{self.game.pk}/3/')
        card = f'#new-task-{self.replacements_task.pk}'
        slot = page.locator(f'{card} tr.new-replacements-row[data-line-index="0"] button[data-repl-slot]')
        editor = page.locator('.repl-editor')

        slot.click()
        expect(editor).to_be_visible()
        page.keyboard.press('Shift+Tab')
        expect(editor).to_be_hidden()
        expect(slot).to_be_focused()

        slot.click()
        expect(editor).to_be_visible()
        for _ in range(3):  # input -> OK -> Стереть -> out
            page.keyboard.press('Tab')
        expect(editor).to_be_hidden()
        expect(slot).to_be_focused()

    def test_teammate_can_submit_next_replacements_line_after_live_update(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        second.goto(url)
        first.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')
        card = f'#new-task-{self.replacements_task.pk}'
        first_row = f'{card} tr.new-replacements-row[data-line-index="0"]'
        second_row = f'{card} tr.new-replacements-row[data-line-index="1"]'

        self.fill_replacement(first, first_row, 'FOO')
        first.locator(f'{first_row} button[type="submit"]').click()
        for page in (first, second):
            expect(page.locator(first_row)).to_have_class(
                re.compile(r'.*new-replacements-row--solved.*'), timeout=10_000,
            )

        self.fill_replacement(second, second_row, 'BAR')
        second.locator(f'{second_row} button[type="submit"]').click()
        for page in (first, second):
            expect(page.locator(second_row)).to_have_class(
                re.compile(r'.*new-replacements-row--solved.*'), timeout=10_000,
            )
            expect(page.get_by_text('Ошибка сети')).to_have_count(0)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_parallel_replacements_inputs_survive_teammate_live_update(self):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.user_one)
        second = self.browser_page_for(self.user_two)
        url = f'{self.live_server_url}/games/{self.game.pk}/3/'
        first.goto(url)
        second.goto(url)
        first_document_id = first.evaluate('window.__interovesDocumentId')
        second_document_id = second.evaluate('window.__interovesDocumentId')
        card = f'#new-task-{self.replacements_task.pk}'
        first_row = f'{card} tr.new-replacements-row[data-line-index="0"]'
        second_row = f'{card} tr.new-replacements-row[data-line-index="1"]'

        self.fill_replacement(first, first_row, 'FOO')
        self.fill_replacement(second, second_row, 'BAR')
        second_guess = second.locator(f'{second_row} button[data-repl-slot] .unsubmitted-replacement')
        second_document_before = second.evaluate('window.__interovesDocumentId')

        held = []

        def hold_second_submit(route):
            if route.request.method == 'POST' and '/send_attempt/' in route.request.url:
                held.append(route)
                return
            route.continue_()

        second.route('**/*', hold_second_submit)
        try:
            second.locator(f'{second_row} button[type="submit"]').click()
            for _ in range(50):
                if held:
                    break
                second.wait_for_timeout(100)
            self.assertTrue(held, 'second replacements submit was not intercepted')

            first.locator(f'{first_row} button[type="submit"]').click()
            expect(first.locator(f'{first_row}')).to_have_class(
                re.compile(r'.*new-replacements-row--solved.*'), timeout=10_000,
            )
            expect(second_guess).to_have_text('BAR', timeout=10_000)
            expect(second_guess).to_be_visible()

            for route in held:
                route.continue_()
            for page in (first, second):
                expect(page.locator(f'{second_row}')).to_have_class(
                    re.compile(r'.*new-replacements-row--solved.*'), timeout=10_000,
                )
                expect(page.get_by_text('Ошибка сети')).to_have_count(0)
        finally:
            for route in held:
                try:
                    route.continue_()
                except Exception:
                    pass
            second.unroute('**/*')

        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_before)

    def test_pending_accept_updates_both_team_pages(self):
        from playwright.sync_api import expect

        first, second, first_document_id, second_document_id = self.open_pending_attempt()
        staff = self.browser_page_for(self.staff)
        staff.goto(f'{self.live_server_url}/support/pending/')
        staff.locator(
            'form:has(input[name="action"][value="accept_pending"]) button[type="submit"]'
        ).first.click()

        for page in (first, second):
            card = page.locator(f'#new-task-{self.pending_task.pk}')
            expect(card).to_have_attribute('data-solved', '1', timeout=10_000)
            expect(card.locator('[data-attempt-mark="ok"]')).to_have_count(1)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    def test_pending_reject_updates_both_team_pages(self):
        from playwright.sync_api import expect

        first, second, first_document_id, second_document_id = self.open_pending_attempt()
        staff = self.browser_page_for(self.staff)
        staff.goto(f'{self.live_server_url}/support/pending/')
        staff.locator(
            'form:has(input[name="action"][value="reject_pending"]) button[type="submit"]'
        ).first.click()

        for page in (first, second):
            card = page.locator(f'#new-task-{self.pending_task.pk}')
            expect(card).to_have_attribute('data-solved', '0', timeout=10_000)
            expect(card.locator('[data-attempt-mark="wrong"]')).to_have_count(1)
            expect(card.locator('[data-attempt-mark="pending"]')).to_have_count(0)
        self.assertEqual(first.evaluate('window.__interovesDocumentId'), first_document_id)
        self.assertEqual(second.evaluate('window.__interovesDocumentId'), second_document_id)

    @patch('games.club.access.archive.user_can_access_scheduled_number', return_value=True)
    @patch('games.club.access.archive.reject_if_club_archive_blocked', return_value=None)
    @patch('games.site.views.daily.timing.scheduled_number_is_public', return_value=True)
    @patch('games.site.pages.play.page.scheduled_number_is_public', return_value=True)
    @patch('games.models.Game.has_access', return_value=True)
    def test_personal_daily_timer_keeps_both_browser_tabs_active(
        self, _game_access, _page_published, _published, _reject_archive,
        _scheduled_access,
    ):
        from playwright.sync_api import expect

        first = self.browser_page_for(self.personal_user)
        second = self.browser_page_for(self.personal_user)
        url = f'{self.live_server_url}/games/realtime_browser_daily/99001/'
        for page in (first, second):
            page.goto(url)
            expect(page.locator('[data-daily-timer]')).to_be_visible(timeout=10_000)

        for _ in range(100):
            timing = self.daily_timing_counts()
            if timing and timing['running'] == 2:
                break
            first.wait_for_timeout(100)
        self.assertIsNotNone(timing)
        self.assertEqual(timing['running'], 2)

        first.locator('[data-daily-timer-pause]').click()

        expect(first.locator('[data-daily-pause-overlay]')).to_be_visible(timeout=5_000)
        expect(second.locator('[data-daily-pause-overlay]')).to_be_hidden(timeout=5_000)

        # The overlay is optimistic: it shows before the pause POST commits.
        for _ in range(100):
            timing = self.daily_timing_counts()
            if timing and (timing['paused'], timing['running'], timing['active_sessions_count']) == (1, 1, 1):
                break
            first.wait_for_timeout(100)
        self.assertEqual(timing['user_id'], self.personal_user.pk)
        self.assertIsNone(timing['team_id'])
        self.assertEqual(timing['active_sessions_count'], 1)
        self.assertEqual(timing['running'], 1)
        self.assertEqual(timing['paused'], 1)

    def test_game_start_boundary_opens_task_without_manual_refresh(self):
        from playwright.sync_api import expect

        self.move_clock_game_boundary_near_now('start')
        page = self.browser_page_for(self.user_one)
        url = f'{self.live_server_url}/games/{self.clock_game.pk}/1/'
        page.goto(url, wait_track=False)
        document_id = page.evaluate('window.__interovesDocumentId')
        expect(page.locator(f'#new-task-{self.clock_task.pk}')).to_have_count(0)

        expect(page.locator(f'#new-task-{self.clock_task.pk}')).to_have_count(
            1, timeout=12_000,
        )
        self.assertNotEqual(page.evaluate('window.__interovesDocumentId'), document_id)

    def test_game_start_during_page_load_still_opens_task(self):
        """The HTML is rendered before the start, its scripts run after it.

        Under load the boundary can pass between the server render and the
        page's JS: the pending boundary is then already in the past, and the
        page must still reload once instead of staying pre-start forever.
        """
        import time

        from playwright.sync_api import expect

        self.move_clock_game_boundary_near_now('start')
        page = self.browser_page_for(self.user_one)

        def delayed_track_script(route):
            time.sleep(8)
            route.continue_()

        page.route('**/js/track_ws.js*', delayed_track_script)
        page.goto(f'{self.live_server_url}/games/{self.clock_game.pk}/1/', wait_track=False)
        document_id = page.evaluate('window.__interovesDocumentId')
        page.unroute('**/js/track_ws.js*')

        expect(page.locator(f'#new-task-{self.clock_task.pk}')).to_have_count(
            1, timeout=12_000,
        )
        self.assertNotEqual(page.evaluate('window.__interovesDocumentId'), document_id)

    def test_game_end_boundary_exposes_post_game_ui_without_manual_refresh(self):
        from playwright.sync_api import expect

        self.move_clock_game_boundary_near_now('end')
        page = self.browser_page_for(self.user_one)
        url = f'{self.live_server_url}/games/{self.clock_game.pk}/1/'
        page.goto(url, wait_track=False)
        document_id = page.evaluate('window.__interovesDocumentId')
        card = page.locator(f'#new-task-{self.clock_task.pk}')
        expect(card).to_have_count(1)
        expect(card.locator('[data-answer-open]')).to_have_count(0)

        expect(card.locator('[data-answer-open]')).to_have_count(1, timeout=12_000)
        self.assertNotEqual(page.evaluate('window.__interovesDocumentId'), document_id)
