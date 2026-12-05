"""Bug #383: a tab restored from before the hints were taken.

The player took hints 1 and 2, Firefox later restored the tab from its cache
(the HTML from before the hints), and asking for them again only answered
«already sent». The page is now never cached, and a repeated hint request
shows the hint.
"""

from __future__ import annotations

from django.test import Client, TestCase

from games.models import GameTaskGroup, Hint, HintAttempt, Task
from games.tests.test_advent import _advent_day, _advent_game


class AnonAdventHintsTests(TestCase):
    def setUp(self):
        from allauth.socialaccount.models import SocialApp
        from django.contrib.sites.models import Site

        site = Site.objects.get_current()
        for provider in ('google', 'yandex', 'vk', 'telegram'):
            app, _ = SocialApp.objects.get_or_create(
                provider=provider, defaults={'name': provider, 'client_id': 't', 'secret': 't'},
            )
            app.sites.add(site)
        _advent_game(start='2020-12-01T00:00:00+03:00')
        self.item = _advent_day(1, answers='ёлка')
        self.task = Task.objects.get(task_group_id=self.item['task_group_id'])
        self.url = '/advent/{}/'.format(GameTaskGroup.objects.get(pk=self.item['link_id']).share_hash)
        previous = None
        for number in ('1', '2', '3'):
            hint = Hint.objects.create(
                task=self.task, number=number, text=f'<p>hint-text-{number}</p>', points_penalty=1,
            )
            if previous is not None:
                hint.required_hints.add(previous)
            previous = hint

    def _hint(self, client, number):
        return client.post(
            '/send_hint_attempt/{}/'.format(self.task.pk),
            {'hint_number': number, 'game_id': 'advent'},
        ).json()

    def test_play_page_is_never_cached(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])

    def test_taken_hints_show_after_reload(self):
        client = Client()
        client.get(self.url)
        self.assertEqual(self._hint(client, '1')['status'], 'ok')
        self.assertEqual(self._hint(client, '2')['status'], 'ok')
        page = client.get(self.url)
        self.assertContains(page, 'hint-text-1')
        self.assertContains(page, 'hint-text-2')
        self.assertNotContains(page, 'hint-text-3')
        self.assertEqual(self._hint(client, '3')['status'], 'ok')

    def test_asking_again_for_a_taken_hint_shows_it(self):
        client = Client()
        client.get(self.url)
        self._hint(client, '1')
        again = self._hint(client, '1')
        self.assertEqual(again['status'], 'ok')
        self.assertTrue(again['already_taken'])
        self.assertIn('hint-text-1', again['update_task_html_new'][str(self.task.pk)])
        self.assertEqual(HintAttempt.objects.filter(hint__task=self.task).count(), 1)
