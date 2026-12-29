"""💡 with a choice of hints in a real browser: Лесенка (offline too) and Цензурка.

../venv/interoves_django/bin/python manage.py test games.tests.test_hint_choice_browser \
    --settings=interoves_django.test_live_settings
"""

import json
import os
import re
import time
from pathlib import Path
from unittest import SkipTest, skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, override_settings

from games.models import ChainTaskState, CheckerType, Game, GameTaskGroup, Task, TaskGroup
from games.models.offline import OfflinePlayRule
from games.tests.test_advent import _user
from games.tests.test_censorly import _make_puzzle_task

WORDS = ['ПЕРВАЯ', 'НЬЮ-ЙОРК', 'ЗАПЯТАЯ', 'ТОЧКА', 'ЛАСТОЧКА']
HINTS = ['после ____ идёт', 'город ____ тут', 'знак ____ там', 'птица ____ и']
SOLVED = re.compile(r'new-raddle-row--solved')


@override_settings(OFFLINE_PLAY_ENABLED=True)
@skipUnless(
    getattr(settings, 'INTEROVES_LIVE_BROWSER_TESTS', False),
    'run with --settings=interoves_django.test_live_settings',
)
class HintChoiceBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as exc:  # pragma: no cover - dependency is in requirements.txt
            raise SkipTest('Playwright Python package is not installed') from exc
        self.expect = expect
        # The ORM is read between the steps of a synchronous Playwright run.
        env = patch.dict(os.environ, {'DJANGO_ALLOW_ASYNC_UNSAFE': '1'})
        env.start()
        self.addCleanup(env.stop)
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        if not Path(playwright.chromium.executable_path).exists():
            raise SkipTest('Playwright Chromium is not installed')
        browser = playwright.chromium.launch(headless=True)
        self.addCleanup(browser.close)

        client = Client()
        client.force_login(_user('hint_choice'))
        # A phone: the narrowest layout is where the bulb and the prices got lost.
        self.context = browser.new_context(viewport={'width': 360, 'height': 780})
        self.context.add_cookies([{
            'name': settings.SESSION_COOKIE_NAME,
            'value': client.cookies[settings.SESSION_COOKIE_NAME].value,
            'url': self.live_server_url,
        }])
        self.context.route('**/*', lambda route: (
            route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort()
        ))
        self.page = self.context.new_page()
        self.page.set_default_timeout(10_000)
        self.page_errors = []
        self.page.on('pageerror', lambda error: self.page_errors.append(str(error)))

    def finish(self):
        self.assertEqual(self.page_errors, [])
        overflow = self.page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
        self.assertLessEqual(overflow, 0)

    def wait_for_state(self, ready, **task):
        """The saved state once ``ready(state)``: queued moves arrive a little later."""
        deadline = time.monotonic() + 15
        state = None
        while time.monotonic() < deadline:
            row = ChainTaskState.objects.filter(**task).first()
            state = json.loads(row.state) if row is not None else None
            if state is not None and ready(state):
                return state
            self.page.wait_for_timeout(100)
        self.fail('state did not arrive: {}'.format(state))

    def choose(self, bulb, index, *, choices, note):
        bulb.click()
        buttons = self.page.locator('.hint-choices__btn')
        self.expect(buttons).to_have_text(choices)
        self.expect(self.page.locator('#new-hint-confirm-text')).to_contain_text(note)
        buttons.nth(index).click()
        # The dialog fades out and takes clicks until it is gone.
        self.expect(self.page.locator('#new-hint-confirm-modal')).to_be_hidden()

    # --- Лесенка ---------------------------------------------------------------

    def open_ladder(self):
        OfflinePlayRule.objects.create(
            task_type='raddle', instant_verdict=True, offline_attempts=True, rollout_percent=100,
        )
        checker, _ = CheckerType.objects.get_or_create(pk='raddle')
        group = TaskGroup.objects.create(label='hint-choice-ladder', points=1)
        self.ladder = Task.objects.create(
            task_group=group, number='1', task_type='raddle', checker=checker, points=1,
            answer='\n'.join(WORDS),
            checker_data=json.dumps({'lengths': [6, '3-4', 7, 5, 8], 'words': WORDS, 'hints': HINTS}),
        )
        GameTaskGroup.objects.create(
            game=Game.objects.get(id='ladder'), task_group=group, number='1', name='Лесенка №1',
        )
        with self.page.expect_response(lambda r: '/raddle_offline_pack/' in r.url):
            self.page.goto(self.live_server_url + '/ladder/1/', wait_until='domcontentloaded')
        # A newcomer is offered the tutorial over the board.
        self.page.get_by_role('button', name='Сразу играть').click()
        self.expect(self.page.locator('#ladder-tutorial-offer')).to_be_hidden()

    def row(self, index):
        return self.page.locator(
            '.new-raddle-table .new-raddle-row[data-word-index="{}"]'.format(index)).first

    def field(self, index):
        return self.row(index).locator('input.new-raddle-input')

    def open_letter(self, index, number, *, note):
        # The card redrawn with the letter asks for a fresh offline pack.
        with self.page.expect_response(lambda r: '/raddle_offline_pack/' in r.url):
            self.choose(
                self.row(index).locator('.new-raddle-assist-btn'), 1, note=note,
                choices=[
                    re.compile(r'Показать нужную подсказку\s*−0\.5 балла'),
                    re.compile(r'Открыть {}-ю букву\s*−0\.2 балла'.format(number)),
                ],
            )

    def test_ladder_letters_stay_in_the_field(self):
        self.open_ladder()
        self.open_letter(1, 1, note='Сейчас за слово 1 балл.')
        self.expect(self.field(1)).to_have_value(re.compile('^Н'))
        self.open_letter(1, 2, note='Сейчас за слово 0.8 балла.')
        self.expect(self.field(1)).to_have_value(re.compile('^НЬ'))

        self.field(1).click()
        for _ in range(4):
            self.page.keyboard.press('Backspace')
        self.expect(self.field(1)).to_have_value(re.compile('^НЬ'))
        self.page.reload(wait_until='domcontentloaded')
        self.expect(self.field(1)).to_have_value(re.compile('^НЬ'))

        self.field(1).click()
        self.page.keyboard.type('юйорк')
        self.expect(self.row(1)).to_have_class(SOLVED)
        state = self.wait_for_state(lambda s: 1 in s['solved_indices'], task=self.ladder)
        self.assertEqual(state['letters'], {'1': 2})
        self.assertAlmostEqual(state['total'], 0.6)
        self.finish()

    def test_ladder_bulb_without_network_keeps_offline_play(self):
        self.open_ladder()
        self.open_letter(1, 1, note='Сейчас за слово 1 балл.')
        self.expect(self.field(1)).to_have_value(re.compile('^Н'))
        self.page.wait_for_function(
            "id => (localStorage.getItem('interoves:raddle-offline:' + id) || '').length > 0",
            arg=str(self.ladder.pk),
        )
        self.context.set_offline(True)
        self.row(3).locator('.new-raddle-assist-btn').click()
        self.page.locator('.hint-choices__btn').nth(1).click()
        self.expect(self.page.locator('#new-hint-confirm-modal')).to_be_hidden()
        self.expect(self.row(3).locator('.new-raddle-word-msg')).to_have_text('Ошибка сети.')

        self.field(1).click()
        self.page.keyboard.type('ьюйорк')
        self.expect(self.row(1)).to_have_class(SOLVED)
        self.context.set_offline(False)
        state = self.wait_for_state(lambda s: 1 in s['solved_indices'], task=self.ladder)
        self.assertEqual(state['letters'], {'1': 1})
        self.assertAlmostEqual(state['total'], 0.8)
        self.finish()

    # --- Цензурка --------------------------------------------------------------

    def test_censorly_opens_title_letters(self):
        game, task, share_hash, _puzzle = _make_puzzle_task(
            title='Московская железная дорога',
            body='Московская железная дорога — одна из дорог России. Поезда ходят быстро.',
        )
        game.is_ready = True
        game.save()
        for item in (task, task.task_group):
            item.points = 20
            item.save()
        self.page.goto('{}/censorly/{}/'.format(self.live_server_url, share_hash), wait_until='domcontentloaded')
        # Next to the field, not behind the guess history.
        bulb = self.page.locator('.censorly__input-row #censorly-hint-btn')
        self.expect(bulb).to_be_visible()
        opened = self.page.locator('#censorly-title .censorly-tok__opened')
        choices = [
            re.compile(r'Открыть слово в тексте\s*−1 балл'),
            re.compile(r'Открыть букву названия\s*−2 балла'),
        ]
        for letters, points in (('М', 20), ('Мо', 18)):
            self.choose(bulb, 1, choices=choices, note='Сейчас за задание {} баллов.'.format(points))
            self.expect(opened).to_have_text([letters])
        self.expect(self.page.locator('#censorly-body .censorly-tok__opened')).to_have_count(0)

        # A guessed word passes the letters on to the next one.
        self.page.fill('#censorly-word', 'московский')
        self.page.keyboard.press('Enter')
        self.expect(opened).to_have_count(0)
        self.choose(bulb, 1, choices=choices, note='Сейчас за задание 16 баллов.')
        self.expect(opened).to_have_text(['ж'])
        self.page.reload(wait_until='domcontentloaded')
        self.expect(opened).to_have_text(['ж'])
        state = self.wait_for_state(lambda s: True, task=task)
        self.assertEqual(state['hints_taken'], 3)
        self.assertEqual(sorted(state['title_letters'].values()), [1, 2])
        self.finish()
