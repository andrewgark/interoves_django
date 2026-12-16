"""Бездна: «Таблица результатов» и «Статистика» заданий по номеру, как у ежедневных."""

import json
import re
from datetime import timedelta
from html import unescape

from django.test import Client, override_settings
from django.utils import timezone

from games.abyss.service import moderate, publish_offer, request_publication, set_fallback
from games.models import AbyssEntry, PlayerCompletedGame, Task
from games.tests.test_abyss import AbyssTestBase


@override_settings(ABYSS_PUBLIC=True)
class AbyssResultsTests(AbyssTestBase):
    def _client(self, user):
        client = Client()
        client.force_login(user)
        return client

    def _assert_results_and_statistics(self, kind, share_hash, client, *, title, answer):
        base = '/abyss/{}/b-1/'.format(kind)
        page = client.get(base).content.decode()
        self.assertIn('data-statistics-url="{}statistics/"'.format(base), page)
        self.assertIn('href="{}results/"'.format(base), page)

        statistics = client.get(base + 'statistics/')
        self.assertEqual(statistics.status_code, 200, statistics.content[:300])
        self.assertEqual(statistics.json()['summary']['solved'], 1)
        self.assertNotIn(share_hash, statistics.content.decode())

        results = client.get(base + 'results/')
        self.assertEqual(results.status_code, 200, results.content[:300])
        html = results.content.decode()
        self.assertIn(title, html)
        self.assertIn('Пётр', html)
        self.assertIn('href="{}"'.format(base), html)
        self.assertNotIn(share_hash, html)
        # Столбец называется номером, как его видят игроки: «Б-1», не адресом.
        self.assertIsNone(re.search(r'>\s*b-1\s*<', html))

        # Кто не решил, статистику не видит; таблицу видят все, как у ежедневных.
        stranger = self._client(self.staff)
        self.assertEqual(stranger.get(base + 'statistics/').status_code, 403)
        unsolved = stranger.get(base + 'results/')
        self.assertEqual(unsolved.status_code, 200)
        # Слова в шапке таблицы — только тому, кто их отгадал.
        table = unsolved.content.decode().split('<table', 1)[-1]
        self.assertIn('Пётр', table)
        self.assertNotIn(answer, table)
        self.assertIsNone(re.search(r'>\s*b-1\s*<', table))

    def test_ladder(self):
        offer = self._published()
        task = Task.objects.get(task_group_id=offer.task_group_id)
        client = self._client(self.player)
        page = client.get('/abyss/ladder/b-1/').content.decode()
        self.assertIn('href="/abyss/ladder/b-1/results/"', page)
        answer = client.post(
            '/send_attempt/{}/'.format(task.pk), {'game_id': 'ladder', 'word_index': '1', 'word': 'РОТ'},
            HTTP_X_INTEROVES_PLAY_MODE='personal',
        )
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        # Карточка, которая приходит в ответ, уже со статистикой.
        self.assertIn('data-statistics-url="/abyss/ladder/b-1/statistics/"', json.dumps(answer.json(), ensure_ascii=False).replace('\\"', '"'))
        self._assert_results_and_statistics('ladder', offer.share_hash, client, title='Лесенка №Б-1', answer='РОТ')
        # Автор по своему хэшу ведёт игроков на номерную таблицу.
        by_hash = self._client(self.author).get('/ladder/{}/'.format(offer.share_hash)).content.decode()
        self.assertIn('href="/abyss/ladder/b-1/results/"', by_hash)
        self.assertIn('data-statistics-url="/abyss/ladder/b-1/statistics/"', by_hash)

    def test_salad(self):
        from games.club.offers.salad import (
            create_offer as create_salad,
            send_offer as send_salad,
            update_offer_content as update_salad,
        )
        from games.console.games.salad import ensure_word_salad_game
        from games.models import WordSaladOffer
        from games.tests.test_offer_salad import VALID_GRID, _ensure_reference_rows

        _ensure_reference_rows()
        ensure_word_salad_game()
        salad = create_salad(self.author, kind=WordSaladOffer.KIND_FULL)
        update_salad(salad, theme='Буквы', grid_text=VALID_GRID, words_text='BCDE\nFGHI\nJKLM\nNOPQ')
        salad = send_salad(WordSaladOffer.objects.get(pk=salad.pk))
        set_fallback('salad', salad, True)
        publish_offer('salad', salad)

        client = self._client(self.player)
        html = client.get('/abyss/salad/b-1/').content.decode()
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(r'name="gameplay_context" value="([^"]+)"', html).group(1)
        for path in ([0, 1, 2, 3], [7, 6, 5, 4], [8, 9, 10, 11], [15, 14, 13, 12]):
            answer = client.post('/send_attempt/{}/'.format(task_id), {
                'gameplay_context': context, 'variable': task_id, 'game_id': 'salad', 'action': 'solve',
                'path': json.dumps(path), 'correct_only': '1',
            }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertEqual(answer.status_code, 200, answer.content[:200])
        self.assertIn('data-statistics-url="/abyss/salad/b-1/statistics/"', json.dumps(answer.json(), ensure_ascii=False).replace('\\"', '"'))
        self._assert_results_and_statistics('salad', salad.share_hash, client, title='Салатик №Б-1', answer='BCDE')

    def test_cryptic(self):
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        cryptic = CrypticOffer.objects.create(
            user=self.author, share_hash=allocate_share_hash(),
            **{key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')},
        )
        moderate(request_publication('cryptic', cryptic, self.author).pk, approve=True)
        cryptic.refresh_from_db()
        client = self._client(self.player)
        client.get('/abyss/cryptic/b-1/')
        task = Task.objects.get(task_group_id=cryptic.task_group_id)
        answer = client.post('/send_attempt/{}/'.format(task.pk), {'text': 'клоп', 'game_id': 'cryptic'})
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        # Карточка после ответа: «Ваш результат» по номеру и статистика под ним.
        card = ''.join(answer.json()['update_task_html_new'].values())
        self.assertIn('Криптик №Б-1', card)
        self.assertIn('/abyss/cryptic/b-1', card)
        self.assertIn('data-statistics-url="/abyss/cryptic/b-1/statistics/"', card)
        self._assert_results_and_statistics('cryptic', cryptic.share_hash, client, title='Криптик №Б-1', answer='клоп')

    def test_alphabetty(self):
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        _ensure_alphabetty_game()
        offer = create_ab(self.author)
        update_ab(offer, word='БЛЯМБУРГЕТОНИК')
        moderate(request_publication('alphabetty', offer, self.author).pk, approve=True)
        client = self._client(self.player)
        client.get('/abyss/alphabetty/b-1/')
        for word in ('год', 'БЛЯМБУРГЕТОНИК'):
            answer = client.post(
                '/abyss/alphabetty/b-1/guess/', data=json.dumps({'word': word}), content_type='application/json',
            )
            self.assertEqual(answer.status_code, 200, answer.content[:200])
        self.assertTrue(answer.json()['won'])
        self._assert_results_and_statistics('alphabetty', offer.share_hash, client, title='Алфавитка №Б-1', answer='БЛЯМБУРГЕТОНИК')

    def test_censorly(self):
        from games.club.offers.censorly import create_offer as create_cz
        from games.models import RandomCensorlyGame
        from games.tests.test_censorly import _make_puzzle_task

        game, _task, party_hash, _puzzle = _make_puzzle_task(title='Москва')
        game.__class__.objects.filter(id='censorly').update(is_ready=True)
        offer = create_cz(self.author, RandomCensorlyGame.objects.get(share_hash=party_hash))
        moderate(request_publication('censorly', offer, self.author).pk, approve=True)
        client = self._client(self.player)
        html = client.get('/abyss/censorly/b-1/').content.decode()
        token = unescape(re.search(r'id="censorly-root"[^>]*data-context-token="([^"]+)"', html).group(1))
        won = client.post(
            '/abyss/censorly/b-1/guess/', data=json.dumps({'word': 'Москва'}), content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=token,
        )
        self.assertEqual(won.json()['status'], 'won')
        self._assert_results_and_statistics('censorly', party_hash, client, title='Цензурка №Б-1', answer='Москва')

    def test_the_author_is_not_in_the_table(self):
        offer = self._published()
        self._complete(offer, self.author)
        html = self._client(self.player).get('/abyss/ladder/b-1/results/').content.decode()
        self.assertNotIn('Анна', html.split('<table', 1)[-1])

    def test_gone_and_deep(self):
        from games.abyss.service import withdraw

        offer = self._published()
        with override_settings(ABYSS_FREE_DAYS=30):
            AbyssEntry.objects.filter(pk=self._entry(offer).pk).update(
                published_at=timezone.now() - timedelta(days=40),
            )
            self.assertEqual(self._client(self.player).get('/abyss/ladder/b-1/results/').status_code, 404)
            self.assertEqual(self._client(self.author).get('/abyss/ladder/b-1/results/').status_code, 200)
        withdraw('ladder', offer, self.author)
        self.assertEqual(self._client(self.player).get('/abyss/ladder/b-1/results/').status_code, 404)
        self.assertFalse(PlayerCompletedGame.objects.exists())
