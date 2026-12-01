from unittest.mock import patch

from django.core.cache import caches
from django.test import SimpleTestCase

from games.puzzles.censorly.article import redact


class TitleOpeningMemoTests(SimpleTestCase):
    def setUp(self):
        redact._title_opening_memo.clear()
        caches['shared'].clear()
        self.addCleanup(redact._title_opening_memo.clear)
        self.addCleanup(caches['shared'].clear)

    def _payload(self, title):
        return {
            'title_tokens': [{'kind': 'content', 'surface': title, 'lemma': title.lower()}],
            'body_tokens': [{'kind': 'content', 'surface': 'кот', 'lemma': 'кот'}],
        }

    def test_each_article_is_matched_once_beyond_sixteen_articles(self):
        titles = ['Кот{}'.format(i) for i in range(20)]
        with patch.object(
            redact, '_title_opening_lemmas_cached', wraps=redact._title_opening_lemmas_cached,
        ) as compute:
            for _round in range(2):
                for title in titles:
                    redact.title_opening_lemmas(self._payload(title))
        self.assertEqual(compute.call_count, len(titles))

    def test_a_fresh_process_reuses_the_shared_cache(self):
        payload = self._payload('Кот')
        first = redact.title_opening_lemmas(payload)
        redact._title_opening_memo.clear()  # as in another process
        with patch.object(redact, '_title_opening_lemmas_cached') as compute:
            self.assertEqual(redact.title_opening_lemmas(payload), first)
        compute.assert_not_called()


class MinimalTitleAttemptsMemoTests(SimpleTestCase):
    def setUp(self):
        from games.puzzles.censorly import play

        self.play = play
        play._minimal_attempts_memo.clear()
        caches['shared'].clear()
        self.addCleanup(play._minimal_attempts_memo.clear)
        self.addCleanup(caches['shared'].clear)

    def _payload(self, title):
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        return build_puzzle_payload(wiki_title=title, body_text='Текст статьи о войне и мире.')

    def test_each_article_is_solved_once_and_a_fresh_process_reuses_it(self):
        war, moscow = self._payload('Война и мир'), self._payload('Москва и москвичи')
        with patch.object(
            self.play, '_minimal_title_attempts', wraps=self.play._minimal_title_attempts,
        ) as compute:
            for _round in range(2):
                self.assertEqual(self.play.minimal_title_attempts(war), 2)
                self.assertEqual(self.play.minimal_title_attempts(moscow), 1)
        self.assertEqual(compute.call_count, 2)

        self.play._minimal_attempts_memo.clear()  # as in another process
        with patch.object(self.play, '_minimal_title_attempts') as compute:
            self.assertEqual(self.play.minimal_title_attempts(war), 2)
        compute.assert_not_called()

    def test_an_unknown_minimum_is_remembered_too(self):
        payload = self._payload('Война и мир')
        with patch.object(self.play, '_minimal_title_attempts', return_value=None) as compute:
            self.assertIsNone(self.play.minimal_title_attempts(payload))
            self.assertIsNone(self.play.minimal_title_attempts(payload))
        compute.assert_called_once()
