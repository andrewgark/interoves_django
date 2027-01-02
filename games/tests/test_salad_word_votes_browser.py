"""Votes on salad answers in a real browser, with a mouse and on a phone.

../venv/interoves_django/bin/python manage.py test games.tests.test_salad_word_votes_browser \
    --settings=interoves_django.test_live_settings
"""

import json
import os
from pathlib import Path
from unittest import SkipTest, skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client

from games.models import CheckerType, Game, GameTaskGroup, SaladWordLike, Task, TaskGroup
from games.tests.test_advent import _user
from games.tests.test_salad_find_suggestions import GRID

WORDS = ['BCDE', 'FGHI', 'JKLM', 'NOPQ']


@skipUnless(
    getattr(settings, 'INTEROVES_LIVE_BROWSER_TESTS', False),
    'run with --settings=interoves_django.test_live_settings',
)
class SaladWordVotesBrowserTests(StaticLiveServerTestCase):
    # The rows that migrations create must survive the flush between the tests.
    serialized_rollback = True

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
        self.browser = playwright.chromium.launch(headless=True)
        self.addCleanup(self.browser.close)

        checker, _ = CheckerType.objects.get_or_create(pk='word_salad')
        group = TaskGroup.objects.create(label='salad-word-votes', points=1)
        self.task = Task.objects.create(
            task_group=group, number='1', task_type='word_salad', checker=checker, points=1,
            checker_data=json.dumps({'grid': GRID, 'words': WORDS}), answer='',
        )
        GameTaskGroup.objects.create(
            game=Game.objects.get(id='salad'), task_group=group, number='1', name='Салатик №1',
        )
        for word, value, count in (('BCDE', 1, 12), ('BCDE', -1, 3), ('FGHI', 1, 4), ('JKLM', -1, 7)):
            for i in range(count):
                SaladWordLike.objects.create(
                    task=self.task, word=word, value=value, anon_key='{}{}{}'.format(word, value, i),
                )

    def open(self, **context_options):
        client = Client()
        self.user = _user('salad_votes')
        client.force_login(self.user)
        context = self.browser.new_context(**context_options)
        context.add_cookies([{
            'name': settings.SESSION_COOKIE_NAME,
            'value': client.cookies[settings.SESSION_COOKIE_NAME].value,
            'url': self.live_server_url,
        }])
        context.route('**/*', lambda route: (
            route.continue_() if route.request.url.startswith(self.live_server_url) else route.abort()
        ))
        self.page = context.new_page()
        self.page.set_default_timeout(10_000)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.add_init_script(
            "localStorage.setItem('section_rules_seen_salad', '1')"
        )
        self.page.goto(self.live_server_url + '/salad/1/', wait_until='domcontentloaded')
        # The rules open by themselves for a newcomer.
        self.page.evaluate(
            "document.querySelectorAll('.new-rules-modal.is-open').forEach(m => "
            "{ m.classList.remove('is-open'); m.hidden = true; }); document.body.style.overflow = ''"
        )

    def vote(self, word):
        return self.page.locator('.new-word-salad__word[data-word-normalized="{}"] [data-word-vote]'.format(word))

    def solve(self, word):
        """Trace the word; the server's card brings the buttons."""
        for letter in word:
            self.page.locator('[data-word-salad-cell][data-letter="{}"]'.format(letter)).click()
        self.expect(self.vote(word).locator('button')).to_have_count(2)

    def shot(self, name):
        folder = os.environ.get('SALAD_VOTES_SHOTS')
        if folder:
            self.page.locator('[data-word-salad-root]').screenshot(path='{}/{}.png'.format(folder, name))

    def finish(self):
        self.assertEqual(self.errors, [])
        overflow = self.page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
        self.assertLessEqual(overflow, 0)

    def my_vote(self, word):
        return SaladWordLike.objects.filter(user=self.user, word=word).values_list('value', flat=True).first()

    def test_mouse_votes_at_once_and_counts_start_hidden(self):
        self.open(viewport={'width': 1200, 'height': 900})
        toggle = self.page.locator('[data-hide-word-votes-toggle]')
        self.expect(toggle).to_have_attribute('aria-pressed', 'true')
        self.expect(self.vote('FGHI')).to_be_hidden()
        toggle.click()
        self.expect(self.vote('FGHI')).to_be_visible()
        # Nobody has voted for it yet: nothing to show before it is found.
        self.expect(self.vote('NOPQ')).to_be_hidden()
        self.shot('mouse-shown')
        self.page.reload(wait_until='domcontentloaded')
        self.expect(self.vote('FGHI')).to_be_visible()
        self.page.locator('[data-hide-word-votes-toggle]').click()
        self.expect(self.vote('FGHI')).to_be_hidden()

        # Hidden for a found word too, until the whole salad is solved.
        self.solve('BCDE')
        self.expect(self.vote('BCDE')).to_be_hidden()
        self.page.locator('[data-hide-word-votes-toggle]').click()
        self.expect(self.vote('BCDE')).to_be_visible()
        up = self.vote('BCDE').locator('[data-word-vote-side="up"]')
        up.click()
        self.expect(up).to_have_attribute('aria-pressed', 'true')
        self.expect(up).to_contain_text('13')
        self.assertEqual(self.my_vote('BCDE'), 1)
        self.vote('BCDE').locator('[data-word-vote-side="down"]').click()
        self.expect(up).to_contain_text('12')
        self.assertEqual(self.my_vote('BCDE'), -1)

        self.page.locator('[data-hide-word-votes-toggle]').click()
        self.expect(self.vote('BCDE')).to_be_hidden()

        # On a solved salad a vote does not open «suggest another category».
        for word in WORDS[1:]:
            self.solve(word)
        # Solved: everything is shown, the button has nothing left to hide.
        for word in WORDS:
            self.expect(self.vote(word)).to_be_visible()
        self.expect(self.page.locator('[data-hide-word-votes-toggle]')).to_have_count(0)
        self.vote('NOPQ').locator('[data-word-vote-side="up"]').click()
        self.expect(self.vote('NOPQ').locator('[data-word-vote-side="up"]')).to_contain_text('1')
        self.assertEqual(self.page.locator('.salad-find-modal.is-open').count(), 0)
        self.shot('mouse-solved')
        self.page.locator('.new-word-salad__word[data-word-normalized="NOPQ"] .new-word-salad__pill').click()
        self.expect(self.page.locator('.salad-find-modal')).to_be_visible()
        self.finish()

    def test_phone_opens_large_buttons(self):
        self.open(viewport={'width': 360, 'height': 780}, has_touch=True, is_mobile=True)
        self.solve('BCDE')
        self.page.locator('[data-hide-word-votes-toggle]').tap()
        self.vote('BCDE').tap()
        pop = self.page.locator('.new-word-vote-pop')
        self.expect(pop).to_contain_text('BCDE')
        self.assertIsNone(self.my_vote('BCDE'))
        self.expect(self.page.get_by_text('Плохое слово')).to_have_count(0)
        box = pop.locator('[data-word-vote-side="down"]').bounding_box()
        self.assertGreaterEqual(min(box['width'], box['height']), 44)
        if os.environ.get('SALAD_VOTES_SHOTS'):
            self.page.screenshot(path=os.environ['SALAD_VOTES_SHOTS'] + '/phone-pop.png')
        pop.locator('[data-word-vote-side="down"]').tap()
        self.expect(pop).to_have_count(0)
        down = self.vote('BCDE').locator('[data-word-vote-side="down"]')
        self.expect(down).to_have_attribute('aria-pressed', 'true')
        self.expect(down).to_contain_text('4')
        self.assertEqual(self.my_vote('BCDE'), -1)
        # A second tap on the counts closes the popup without a vote.
        self.vote('BCDE').tap()
        self.expect(pop).to_be_visible()
        self.vote('BCDE').tap()
        self.expect(pop).to_have_count(0)
        self.shot('phone-shown')
        self.finish()
