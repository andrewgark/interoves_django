"""The hunt's pages in English carry no Russian interface text.

A visitor who chose English sees the whole page in English: text, tooltips,
labels, hidden modals and the strings of inline scripts. A new Russian string
on these pages fails here until it gets an entry in games/site/ui_copy/en.py
(server) or static/js/ui_lang.js (scripts) and goes through ``{% ui %}`` / ``T()``.
Scripts loaded from static files are not read here.
"""

import json
import re
from html.parser import HTMLParser

from django.test import Client, TestCase

from games.models import Task
from games.tests.test_advent import _advent_day, _advent_game, _english, _user

_CYRILLIC = re.compile(r'[А-Яа-яЁё]')
_SHOWN_ATTRS = frozenset({'title', 'aria-label', 'placeholder', 'alt', 'value', 'content', 'data-tooltip'})
_VOID = frozenset({'br', 'img', 'input', 'meta', 'link', 'hr', 'source', 'path', 'use', 'circle', 'rect', 'line'})
# A Russian literal in an inline script is fine when it is the key of a translation.
_SCRIPT_LITERAL = re.compile(r"(\w*\(?)'([^'\n]*[А-Яа-яЁё][^'\n]*)'")
_TRANSLATING_CALLS = frozenset({'T(', 'tUi(', 't('})
ALLOWED = (
    'Русский',  # the switch names the language in that language
    re.compile(r'^День \d+$'),  # the console's placeholder day name; the hunt's editors name days in English
)


class _RussianText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open_tags = []
        self.found = []

    def handle_starttag(self, tag, attrs):
        if tag not in _VOID:
            self.open_tags.append(tag)
        for name, value in attrs:
            if value and _CYRILLIC.search(value) and (name in _SHOWN_ATTRS or name.startswith('data-')):
                self.found.append('<{} {}="{}">'.format(tag, name, value))

    def handle_endtag(self, tag):
        while self.open_tags and self.open_tags.pop() != tag:
            pass

    def handle_data(self, data):
        if not _CYRILLIC.search(data) or 'style' in self.open_tags:
            return
        if 'script' in self.open_tags:
            self.found += [
                'script: ' + m.group(2) for m in _SCRIPT_LITERAL.finditer(data)
                if m.group(1) not in _TRANSLATING_CALLS
            ]
        else:
            self.found.append(' '.join(data.split()))


def _allowed(text):
    return any(rule.match(text) if hasattr(rule, 'match') else rule in text for rule in ALLOWED)


def russian_text(html):
    parser = _RussianText()
    parser.feed(html)
    return sorted({text for text in parser.found if not _allowed(text)})


class HuntPagesInEnglishTests(TestCase):
    def setUp(self):
        from allauth.socialaccount.models import SocialApp
        from django.contrib.sites.models import Site

        site = Site.objects.get_current()
        for provider in ('google', 'vk', 'yandex'):
            app, _ = SocialApp.objects.get_or_create(
                provider=provider, defaults={'name': provider, 'client_id': 'test', 'secret': 'test'},
            )
            app.sites.add(site)
        _advent_game(start='2020-12-01T00:00:00+03:00')
        item = _advent_day(1, answers='snow')
        _advent_day(2, answers='frost')
        self.task = Task.objects.get(task_group_id=item['task_group_id'])

    def assertEnglish(self, client, url):
        response = client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertContains(response, 'data-ui-lang="en"')
        self.assertEqual(russian_text(response.content.decode()), [], url)

    def test_guest(self):
        client = _english(Client())
        for url in ('/advent/', '/advent/1/', '/advent/2/', '/advent/1/results/', '/advent/results/'):
            self.assertEnglish(client, url)

    def test_player_who_solved_a_day(self):
        client = _english(Client())
        client.force_login(_user('hunt_english_player'))
        client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'rain', 'game_id': 'advent'})
        response = client.post('/send_attempt/{}/'.format(self.task.pk), {'text': 'snow', 'game_id': 'advent'})
        self.assertEqual(russian_text(''.join(
            value for value in response.json().values() if isinstance(value, str)
        )), [])
        for url in ('/advent/', '/advent/1/', '/advent/2/', '/advent/1/results/', '/advent/results/'):
            self.assertEnglish(client, url)
        statistics = client.get('/daily-statistics/advent/1/').json()
        self.assertFalse(_CYRILLIC.search(json.dumps(statistics, ensure_ascii=False)), statistics)
