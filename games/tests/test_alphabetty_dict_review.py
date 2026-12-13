"""The 22:00 Yerevan review of pending Alphabetty dictionary words."""

import html
import re
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase

from games.daily.catalog.alphabetty import ALPHABETTY_GAME_ID
from games.models import AlphabettyDictSuggestion, Game
from games.ops.telegram.bot.callbacks import handle_callback_query
from games.ops.telegram.channels import alphabetty_dict as review
from games.ops.telegram.channels.alphabetty_dict import (
    ARTICLE,
    DISAMBIGUATION,
    MISSING,
    REDIRECT,
    UNKNOWN,
    ReviewItem,
    WikiHit,
)
from games.puzzles.alphabetty import dicts

YEREVAN = ZoneInfo('Asia/Yerevan')


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class FakeWikipedia:
    """``action=query`` over a fixed set of pages, redirects and disambiguations."""

    def __init__(self, articles=(), disambiguations=(), redirects=None, fail=False):
        self.articles = set(articles)
        self.disambiguations = set(disambiguations)
        self.redirects = dict(redirects or {})
        self.fail = fail
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        titles = params['titles'].split('|')
        self.calls.append(titles)
        if self.fail:
            raise ConnectionError('wikipedia is down')
        normalized, redirects, pages = [], [], {}
        for title in titles:
            name = title[:1].upper() + title[1:]
            if name != title:
                normalized.append({'from': title, 'to': name})
            target = self.redirects.get(name)
            if target:
                redirects.append({'from': name, 'to': target})
                name = target
            if name in self.articles:
                pages[name] = {'title': name}
            elif name in self.disambiguations:
                pages[name] = {'title': name, 'pageprops': {'disambiguation': ''}}
            else:
                pages[name] = {'title': name, 'missing': True}
        return _Response({'query': {
            'normalized': normalized,
            'redirects': redirects,
            'pages': list(pages.values()),
        }})


class WikipediaLookupTests(SimpleTestCase):
    def test_article_disambiguation_redirect_and_missing(self):
        wiki = FakeWikipedia(
            articles={'Аппорт', 'Круассан'},
            disambiguations={'ТГА'},
            redirects={'Круасан': 'Круассан'},
        )
        hits = review.lookup_wikipedia(['АППОРТ', 'ТГА', 'КРУАСАН', 'НЕРАДОСТЬ'], session=wiki)
        self.assertEqual(hits['АППОРТ'], WikiHit(ARTICLE, 'Аппорт'))
        # Only the all-caps spelling has a page: an abbreviation.
        self.assertEqual(hits['ТГА'], WikiHit(DISAMBIGUATION, 'ТГА'))
        self.assertEqual(hits['КРУАСАН'], WikiHit(REDIRECT, 'Круассан'))
        self.assertEqual(hits['НЕРАДОСТЬ'], WikiHit(MISSING))
        self.assertEqual(len(wiki.calls), 1)

    def test_redirect_to_the_same_word_counts_as_its_article(self):
        wiki = FakeWikipedia(articles={'Ёж'}, redirects={'Еж': 'Ёж'})
        self.assertEqual(review.lookup_wikipedia(['ЕЖ'], session=wiki)['ЕЖ'], WikiHit(ARTICLE, 'Ёж'))

    def test_titles_go_in_batches_of_fifty(self):
        words = ['СЛОВО' + 'А' * i for i in range(1, 41)]
        wiki = FakeWikipedia()
        review.lookup_wikipedia(words, session=wiki)
        self.assertEqual([len(call) for call in wiki.calls], [50, 30])

    def test_failure_marks_words_unchecked(self):
        hits = review.lookup_wikipedia(['АППОРТ'], session=FakeWikipedia(fail=True))
        self.assertEqual(hits['АППОРТ'], WikiHit(UNKNOWN))


def _item(pk, word, kind=MISSING, title='', count=1):
    return ReviewItem(pk, word, count, WikiHit(kind, title))


class ReviewMessageTests(SimpleTestCase):
    def test_lines_links_and_buttons(self):
        items = [
            _item(1, 'АППОРТ', ARTICLE, 'Аппорт', count=3),
            _item(2, 'ГЕК', DISAMBIGUATION, 'Гек'),
            _item(3, 'КРУАСАН', REDIRECT, 'Круассан'),
            _item(4, 'НЕРАДОСТЬ'),
            _item(5, 'ЧПОК', UNKNOWN),
        ]
        [(text, keyboard)] = review.build_review_messages(items)
        self.assertIn('Словарь Алфавитки: 5 слов на проверку', text)
        self.assertNotIn('(1/1)', text)
        self.assertIn('1. <b>АППОРТ</b> ×3', text)
        self.assertIn('2. <b>ГЕК</b>\n', text)
        self.assertIn('<a href="https://ru.wikipedia.org/wiki/%D0%90%D0%BF%D0%BF%D0%BE%D1%80%D1%82">Аппорт</a>', text)
        self.assertIn('(неоднозначность)', text)
        self.assertIn('↪️ <a href="https://ru.wikipedia.org/wiki/', text)
        self.assertIn('❔ вики не проверена', text)
        # Google gets the word in quotes, lowercase.
        self.assertIn('https://www.google.com/search?q=%22%D0%B0%D0%BF%D0%BF%D0%BE%D1%80%D1%82%22', text)
        for heading in review.GROUP_HEADINGS.values():
            self.assertEqual(text.count(heading), 1)
        self.assertNotIn(' · ', text)

        rows = keyboard['inline_keyboard']
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0], [
            {'text': '1 АППОРТ ✅', 'callback_data': 'abdict:approve:1'},
            {'text': '✖️', 'callback_data': 'abdict:reject:1'},
        ])
        self.assertEqual(rows[-1], review.reject_rest_row())
        self.assertNotIn('abdict:answer', str(keyboard))
        self.assertTrue(all(len(button['callback_data'].encode()) <= 64 for row in rows for button in row))

    def test_split_into_messages_of_ten_with_running_numbers(self):
        items = [_item(i, 'СЛОВО' + 'А' * i) for i in range(1, 24)]
        messages = review.build_review_messages(items)
        self.assertEqual(len(messages), 3)
        self.assertIn('23 слова на проверку</b> (1/3)', messages[0][0])
        self.assertIn('(3/3)', messages[2][0])
        self.assertIn('11. <b>', messages[1][0])
        self.assertEqual(len(messages[2][1]['inline_keyboard']), 4)
        # Telegram's 4096 limit counts the text after parsing: hrefs are not in it.
        longest = [_item(i, 'Щ' * 40, ARTICLE, 'Щ' * 40, count=999) for i in range(10)]
        visible = html.unescape(re.sub(r'<[^>]+>', '', review.build_review_messages(longest)[0][0]))
        self.assertLess(len(visible), 2000)

    def test_plural(self):
        self.assertEqual(
            [review._plural(n, 'слово', 'слова', 'слов') for n in (1, 2, 5, 11, 21, 22, 112)],
            ['слово', 'слова', 'слов', 'слов', 'слово', 'слова', 'слов'],
        )


class ReviewTickTests(TestCase):
    def setUp(self):
        Game.objects.get_or_create(id=ALPHABETTY_GAME_ID, defaults={'name': 'Алфавитка', 'author': 'a'})
        self.wiki = FakeWikipedia(articles={'Аппорт'})

    def _tick(self, hour, minute=0, day=13):
        now = datetime(2026, 12, day, hour, minute, tzinfo=YEREVAN)
        return review.process_dict_review_tick(now=now, session=self.wiki)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_sends_once_from_22_yerevan(self, send_mock):
        AlphabettyDictSuggestion.objects.create(word='АППОРТ', suggest_count=2)
        AlphabettyDictSuggestion.objects.create(word='ЗАЮШ')
        AlphabettyDictSuggestion.objects.create(word='КРУД', status=AlphabettyDictSuggestion.STATUS_REJECTED)

        self.assertEqual(self._tick(21, 59)['sent'], 0)
        send_mock.assert_not_called()

        stats = self._tick(22, 3)
        self.assertEqual(stats, {'sent': 1, 'words': 2})
        text = send_mock.call_args.args[0]
        self.assertLess(text.index('АППОРТ'), text.index('ЗАЮШ'))
        self.assertNotIn('КРУД', text)
        self.assertTrue(send_mock.call_args.kwargs['force'])

        self._tick(23, 30)
        self.assertEqual(send_mock.call_count, 1)
        self._tick(22, 0, day=14)
        self.assertEqual(send_mock.call_count, 2)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=False)
    def test_failed_send_retries_next_minute(self, send_mock):
        AlphabettyDictSuggestion.objects.create(word='ЗАЮШ')
        self._tick(22, 0)
        self._tick(22, 1)
        self.assertEqual(send_mock.call_count, 2)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_nothing_pending_sends_nothing(self, send_mock):
        self.assertEqual(self._tick(22, 0), {'sent': 0, 'words': 0})
        send_mock.assert_not_called()
        self.assertEqual(self.wiki.calls, [])


@patch('games.ops.telegram.bot.callbacks.answer_callback_query')
@patch('games.ops.telegram.transport.api.answer_callback_query')
@patch('games.ops.telegram.bot.callbacks.edit_message_reply_markup')
@patch('games.ops.telegram.transport.api.edit_message_reply_markup')
class ReviewButtonTests(TestCase):
    def setUp(self):
        self.words = [
            AlphabettyDictSuggestion.objects.create(word=word)
            for word in ('АППОРТ', 'ЗАЮШ', 'МОПХ')
        ]
        items = [_item(s.pk, s.word) for s in self.words]
        [(_text, self.markup)] = review.build_review_messages(items)

    def _press(self, data, markup=None):
        handle_callback_query({
            'id': 'cb',
            'data': data,
            'message': {'chat': {'id': 1}, 'message_id': 7, 'reply_markup': markup or self.markup},
        })

    @staticmethod
    def _sent_markup(*edit_mocks):
        calls = [mock.call_args for mock in edit_mocks if mock.called]
        return calls[-1].kwargs['reply_markup']

    def test_word_button_marks_only_its_row(self, api_edit, cb_edit, api_answer, cb_answer):
        appport, zayush, _mopkh = self.words
        self._press('abdict:approve:{}'.format(appport.pk))
        appport.refresh_from_db()
        self.assertEqual(appport.status, AlphabettyDictSuggestion.STATUS_APPROVED)
        rows = self._sent_markup(api_edit, cb_edit)['inline_keyboard']
        self.assertEqual(rows[0], [{
            'text': '1 АППОРТ: ✅ в словаре', 'callback_data': 'abdict:done:{}'.format(appport.pk),
        }])
        self.assertEqual(rows[1], self.markup['inline_keyboard'][1])
        self.assertEqual(rows[-1], review.reject_rest_row())

        self._press('abdict:reject:{}'.format(zayush.pk), markup={'inline_keyboard': rows})
        zayush.refresh_from_db()
        self.assertEqual(zayush.status, AlphabettyDictSuggestion.STATUS_REJECTED)
        rows = self._sent_markup(api_edit, cb_edit)['inline_keyboard']
        self.assertEqual(rows[1][0]['text'], '2 ЗАЮШ: ✖️ отклонено')

    def test_reject_rest_asks_then_rejects_only_pending(self, api_edit, cb_edit, api_answer, cb_answer):
        appport, zayush, mopkh = self.words
        # Approved elsewhere after the message went out: stays approved.
        AlphabettyDictSuggestion.objects.filter(pk=appport.pk).update(
            status=AlphabettyDictSuggestion.STATUS_APPROVED,
        )
        self._press('abdict:rejectrest:0')
        self.assertEqual(
            AlphabettyDictSuggestion.objects.filter(status=AlphabettyDictSuggestion.STATUS_REJECTED).count(), 0,
        )
        asking = self._sent_markup(api_edit, cb_edit)
        self.assertEqual(asking['inline_keyboard'][-1], review.confirm_rest_row(3))

        self._press('abdict:rejectrestno:0', markup=asking)
        self.assertEqual(self._sent_markup(api_edit, cb_edit)['inline_keyboard'][-1], review.reject_rest_row())

        self._press('abdict:rejectrestok:0', markup=asking)
        statuses = dict(AlphabettyDictSuggestion.objects.values_list('word', 'status'))
        self.assertEqual(statuses, {
            'АППОРТ': AlphabettyDictSuggestion.STATUS_APPROVED,
            'ЗАЮШ': AlphabettyDictSuggestion.STATUS_REJECTED,
            'МОПХ': AlphabettyDictSuggestion.STATUS_REJECTED,
        })
        rows = self._sent_markup(api_edit, cb_edit)['inline_keyboard']
        self.assertEqual([row[0]['text'] for row in rows], [
            '1 АППОРТ: ✅ в словаре', '2 ЗАЮШ: ✖️ отклонено', '3 МОПХ: ✖️ отклонено',
        ])

    def test_word_decision_resets_a_pending_confirmation(self, api_edit, cb_edit, api_answer, cb_answer):
        rows = list(self.markup['inline_keyboard'][:-1]) + [review.confirm_rest_row(3)]
        self._press('abdict:reject:{}'.format(self.words[0].pk), markup={'inline_keyboard': rows})
        self.assertEqual(self._sent_markup(api_edit, cb_edit)['inline_keyboard'][-1], review.reject_rest_row())

    def test_last_word_removes_the_reject_rest_row(self, api_edit, cb_edit, api_answer, cb_answer):
        [(_text, markup)] = review.build_review_messages([_item(self.words[0].pk, 'АППОРТ')])
        self._press('abdict:approve:{}'.format(self.words[0].pk), markup=markup)
        rows = self._sent_markup(api_edit, cb_edit)['inline_keyboard']
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][0]['callback_data'].startswith('abdict:done:'))


class ApprovedExtrasTtlTests(TestCase):
    def tearDown(self):
        dicts.invalidate_dict_caches()

    def test_other_processes_see_a_decision_within_the_ttl(self):
        dicts.invalidate_dict_caches()
        self.assertNotIn('АППОРТ', dicts.get_approved_extras())
        # A decision made in another process: this one's cache is not reset.
        AlphabettyDictSuggestion.objects.create(word='АППОРТ', status=AlphabettyDictSuggestion.STATUS_APPROVED)
        self.assertNotIn('АППОРТ', dicts.get_approved_extras())
        with patch('games.puzzles.alphabetty.dicts.time.monotonic', return_value=dicts._approved_loaded_at + 61):
            self.assertIn('АППОРТ', dicts.get_approved_extras())
