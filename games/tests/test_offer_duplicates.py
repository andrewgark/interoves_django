"""Проверка дублей: что видит автор, что редактор и что не должно утечь."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from games.club.offers import alphabetty, censorly
from games.club.offers.duplicates import NOTHING_FOUND
from games.console.games.alphabetty import create_alphabetty
from games.console.games.censorly import list_censorly_offers
from games.console.people.banned import add_banned_word
from games.daily.page.section import MOSCOW
from games.models import (
    AbyssEntry,
    CensorlyOffer,
    Game,
    GameTaskGroup,
    PlayerCompletedGame,
    Profile,
    RandomCensorlyGame,
)
from games.tests.test_censorly import _make_puzzle_task
from games.tests.test_offer_ladder import _ensure_reference_rows


def _user(name):
    user = User.objects.create_user(name, password='x')
    Profile.objects.create(
        user=user, first_name=name, last_name='Т', telegram_handle=name, telegram_verified=True,
    )
    return user


def _start(days_ago):
    """Старт расписания: №1 вышел days_ago дней назад."""
    return (timezone.now().astimezone(MOSCOW) - timedelta(days=days_ago)).strftime('%Y-%m-%dT00:00:00+03:00')


def _solve(user, link):
    PlayerCompletedGame.objects.create(
        user=user, game=link.game, task_group=link.task_group, game_kind=link.game_id,
        game_instance_id='t:{}'.format(link.pk), result=PlayerCompletedGame.RESULT_SOLVED,
    )


class AlphabettyDuplicateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.author = _user('author')
        cls.other = _user('other')
        cls.game, _ = Game.objects.get_or_create(id='alphabetty', defaults={'name': 'Алфавитка'})
        GameTaskGroup.objects.filter(game=cls.game).delete()
        # №1 и №2 создаём до старта, затем двигаем старт: вчера, сегодня, завтра.
        cls.game.tags = {'alphabetty_publish_start': '2099-01-01T00:00:00+03:00'}
        cls.game.save(update_fields=['tags'])
        for number, word in enumerate(('ЁЛКА', 'КОМЕТА', 'РАДУГА'), start=1):
            create_alphabetty(at_number=number, word=word)
        cls.game.refresh_from_db()
        cls.game.tags = {**cls.game.tags, 'alphabetty_publish_start': _start(1)}
        cls.game.save(update_fields=['tags'])

    def _link(self, number):
        return GameTaskGroup.objects.get(game=self.game, number=str(number))

    def _draft(self, word, user=None):
        return alphabetty.update_offer_content(alphabetty.create_offer(user or self.author), word=word)

    def _check(self, word):
        return alphabetty.check_word(alphabetty.create_offer(self.author), word)

    def test_past_word_hides_the_number_until_solved(self):
        note = self._check('ёлка')
        self.assertTrue(note['blocks'])
        self.assertEqual((note['text'], note['url']), ('Такая уже была в ежедневных.', ''))
        _solve(self.author, self._link(1))
        note = self._check('елка')
        self.assertIn('№1', note['text'])
        self.assertEqual(note['url'], '/alphabetty/1/')

    def test_today_and_future_words_do_not_leak(self):
        add_banned_word(self.game, 'ЗАПРЕТ')
        alphabetty.send_offer(self._draft('ЧУЖОЕ', user=self.other))
        clean = self._check('НЕБЫВАЛОЕ')
        self.assertEqual(clean['text'], NOTHING_FOUND)
        for word in ('КОМЕТА', 'РАДУГА', 'ЗАПРЕТ', 'ЧУЖОЕ'):
            self.assertEqual(self._check(word), clean, word)
        self.assertEqual(alphabetty.send_offer(self._draft('РАДУГА')).status, 'sent')
        _solve(self.author, self._link(2))
        self.assertEqual(self._check('КОМЕТА')['text'], 'Это сегодняшний выпуск.')

    def test_send_refuses_a_past_word_but_keeps_the_draft(self):
        offer = self._draft('ЕЛКА')
        with self.assertRaisesMessage(alphabetty.AlphabettyOfferError, 'уже была'):
            alphabetty.send_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, 'draft')

    def test_own_offers(self):
        draft = self._draft('СВОЕ')
        self.assertEqual(alphabetty.check_word(draft, 'СВОЕ')['text'], NOTHING_FOUND)
        self.assertIn('черновик', self._check('СВОЕ')['text'])
        alphabetty.send_offer(draft)
        note = self._check('СВОЕ')
        self.assertTrue(note['blocks'])
        self.assertIn('Вы её уже предлагали', note['text'])

    def test_editor_sees_everything_and_the_author_rows_do_not(self):
        add_banned_word(self.game, 'РАДУГА')
        alphabetty.send_offer(self._draft('РАДУГА', user=self.other))
        alphabetty.send_offer(self._draft('РАДУГА'))
        row = next(r for r in alphabetty.list_sent_offers() if r.user_id == self.author.pk)
        texts = ' | '.join(d['text'] for d in row.duplicates)
        self.assertIn('стоит в расписании, №3', texts)
        self.assertIn('запрещённых', texts)
        self.assertIn('предложение #', texts)
        self.assertEqual(len(row.duplicates), 3)
        self.assertIsNone(alphabetty.list_user_offers(self.author)[0].duplicates)

    def test_admin_chat_message_names_the_duplicate(self):
        from games.ops.telegram.bot.notify import format_alphabetty_offer_message

        offer = alphabetty.send_offer(self._draft('РАДУГА'))
        self.assertIn('Дубль: стоит в расписании, №3', format_alphabetty_offer_message(offer))

    def test_endpoint_is_for_the_owner_only(self):
        offer = self._draft('СВОЕ')
        url = '/create_alphabetty/{}/check/'.format(offer.pk)
        self.client.force_login(self.author)
        self.assertTrue(self.client.get(url, {'word': 'елка'}).json()['note']['blocks'])
        self.assertContains(self.client.get('/create_alphabetty/'), 'offer-word-note')
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url, {'word': 'елка'}).status_code, 404)


class CensorlyDuplicateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = _user('author')
        cls.other = _user('other')

    def _party(self, title):
        return RandomCensorlyGame.objects.get(share_hash=_make_puzzle_task(title=title)[2])

    def _daily(self, title, *, days_ago):
        """Выпуск №1 по статье; отдельная партия с тем же названием остаётся."""
        import copy

        party = self._party(title)
        source = party.task_group.tasks.first()
        group = copy.copy(party.task_group)
        group.pk = None
        group.save()
        task = copy.copy(source)
        task.pk = None
        task._state.adding = True
        task.task_group = group
        task.save()
        Game.objects.filter(pk='censorly').update(tags={'censorly_publish_start': _start(days_ago)})
        GameTaskGroup.objects.create(game_id='censorly', task_group=group, number='1', name='Цензурка #1')
        return party

    def test_past_article_is_refused_also_under_its_old_title(self):
        party = self._daily('Москва', days_ago=5)
        with self.assertRaisesMessage(censorly.CensorlyOfferError, 'уже была'):
            censorly.create_offer(self.author, party)
        renamed = self._party('Город Москва')
        with self.assertRaisesMessage(censorly.CensorlyOfferError, 'уже была'):
            censorly.create_offer(self.author, renamed, other_titles=['Москва'])

    def test_future_article_is_sent_and_flagged_for_the_editor(self):
        party = self._daily('Москва', days_ago=-3)
        offer = censorly.send_offer(censorly.create_offer(self.author, party))
        self.assertEqual(offer.status, CensorlyOffer.STATUS_SENT)
        self.assertNotIn('duplicates', censorly.serialize_offer(offer).to_dict())
        self.assertIn('стоит в расписании, №1', list_censorly_offers()[0]['duplicates'][0]['text'])

    def test_article_published_in_the_abyss_is_refused(self):
        party = self._party('Москва')
        offer = censorly.create_offer(self.other, party)
        entry = AbyssEntry.objects.create(
            kind='censorly', offer_id=offer.pk, task_group=party.task_group, author=self.other,
            status=AbyssEntry.STATUS_PENDING,
        )
        self.assertEqual(self._suggest(['Москва'])['notes'], {})
        AbyssEntry.objects.filter(pk=entry.pk).update(status=AbyssEntry.STATUS_PUBLISHED)
        with self.assertRaisesMessage(censorly.CensorlyOfferError, 'уже есть в Бездне'):
            censorly.create_offer(self.author, party)

    def _suggest(self, titles):
        self.client.force_login(self.author)
        with patch('games.site.views.offers.censorly.suggest_article_titles', return_value=titles):
            return self.client.get('/create_censorly/suggest/', {'q': 'Мос'}).json()

    def test_suggestions_mark_only_past_articles(self):
        self._daily('Москва', days_ago=5)
        data = self._suggest(['Москва', 'Мост'])
        self.assertEqual(data['titles'], ['Москва', 'Мост'])
        self.assertEqual(list(data['notes']), ['Москва'])
        self.assertEqual(data['notes']['Москва']['short'], 'уже была')
        Game.objects.filter(pk='censorly').update(tags={'censorly_publish_start': _start(-3)})
        self.assertEqual(self._suggest(['Москва', 'Мост'])['notes'], {})

    def test_create_endpoint_checks_old_titles(self):
        self._daily('Москва', days_ago=5)
        renamed = self._party('Город Москва')
        self.client.force_login(self.author)
        with patch('games.site.views.offers.censorly.create_from_title', return_value=renamed), \
                patch('games.site.views.offers.censorly.article_redirect_titles', return_value=['Москва']):
            response = self.client.post(
                '/create_censorly/create/', data=json.dumps({'title': 'Город Москва'}),
                content_type='application/json',
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn('уже была', response.json()['error'])
