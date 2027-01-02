"""Бездна: как задания попадают туда и уходят, кнопки в админ-чате, каталог и видимость."""

import json
import re
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings

from games.abyss.catalog import SORT_BEST, SORT_NEW, catalog, hub_teaser, wilson_lower_bound
from games.abyss.service import (
    AbyssError,
    accept_invitation,
    author_is_trusted,
    entry_for_offer,
    moderate,
    publish_offer,
    request_publication,
    set_fallback,
    withdraw,
)
from games.club.offers.ladder import create_offer, send_offer, update_offer_content
from games.models import AbyssEntry, LadderOffer, Like, PlayerCompletedGame, Profile, Task
from games.notifications.models import Notification
from games.ops.analytics.events import game_instance_id_for_task_group
from games.ops.telegram.bot.abyss import entry_keyboard, handle_abyss_callback
from games.ops.telegram.bot.offers import handle_offer_callback, offer_keyboard
from games.tests.test_offer_ladder import _ensure_reference_rows, _ensure_social_apps, _make_ladder_game

API = 'games.ops.telegram.transport.api'


def _profile(user, first, last):
    Profile.objects.create(
        user=user, first_name=first, last_name=last,
        telegram_handle=user.username, telegram_verified=True,
    )
    return user


class AbyssTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        _ensure_social_apps()
        cls.game = _make_ladder_game()
        cls.author = _profile(User.objects.create_user('author', password='x'), 'Анна', 'Автор')
        cls.player = _profile(User.objects.create_user('player', password='x'), 'Пётр', 'Игрок')
        cls.staff = _profile(User.objects.create_user('staff', password='x', is_staff=True), 'S', 'T')

    def _draft(self, *, title='Столицы наоборот', user=None):
        offer = create_offer(user or self.author)
        update_offer_content(
            offer, words=['КОТ', 'РОТ', 'РОД'], hints=['подсказка', 'подсказка'],
            intro='Описание перед лесенкой', title=title,
            author='Анна Автор', comment='', mixed_script=False,
        )
        return LadderOffer.objects.get(pk=offer.pk)

    def _sent(self, *, title='Столицы наоборот', fallback=False):
        offer = send_offer(self._draft(title=title))
        if fallback:
            set_fallback('ladder', offer, True)
        return offer

    def _published(self, title='Столицы наоборот'):
        """Отправлено с согласием на Бездну, модератор выложил."""
        offer = self._sent(title=title, fallback=True)
        publish_offer('ladder', offer)
        return LadderOffer.objects.get(pk=offer.pk)

    def _entry(self, offer):
        return AbyssEntry.objects.get(kind='ladder', offer_id=offer.pk)

    def _like(self, offer, user, value=1, anon_key=None):
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Like.manager.set_actor_reaction(task, value, user=user, anon_key=anon_key)

    def _complete(self, offer, user, anon_key=None):
        PlayerCompletedGame.objects.create(
            user=user, anon_key=anon_key, game=self.game, task_group=offer.task_group, game_kind='ladder',
            game_instance_id=game_instance_id_for_task_group(self.game, offer.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )


class ModeratorPublishTests(AbyssTestBase):
    def test_with_consent_the_offer_is_published(self):
        offer = self._sent(fallback=True)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_FALLBACK)

        entry = publish_offer('ladder', offer, by=self.staff)

        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ABYSS)
        self.assertEqual(offer.status_label, 'В Бездне')
        self.assertFalse(offer.can_author_edit())
        self.assertEqual(entry.status, AbyssEntry.STATUS_PUBLISHED)
        self.assertEqual(entry.task_group_id, offer.task_group_id)
        self.assertEqual(entry.author, self.author)
        self.assertEqual(entry.published_by, self.staff)
        self.assertIsNotNone(entry.published_at)

    def test_without_consent_the_author_is_asked(self):
        offer = self._sent()
        entry = publish_offer('ladder', offer)
        self.assertEqual(entry.status, AbyssEntry.STATUS_INVITED)
        self.assertEqual(catalog()['rows'], [])

        accept_invitation('ladder', offer, self.author)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_PUBLISHED)
        self.assertEqual(len(catalog()['rows']), 1)

    def test_declined_invitation_returns_a_draft(self):
        offer = self._sent()
        publish_offer('ladder', offer)
        with self.assertRaisesMessage(AbyssError, 'не ваше'):
            withdraw('ladder', offer, self.player)

        withdraw('ladder', offer, self.author)

        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        self.assertTrue(offer.can_author_edit())
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_WITHDRAWN)
        with self.assertRaisesMessage(AbyssError, 'неактуально'):
            accept_invitation('ladder', offer, self.author)

    def test_consent_can_be_taken_back_before_the_decision(self):
        offer = self._sent(fallback=True)
        set_fallback('ladder', offer, False)
        self.assertFalse(AbyssEntry.objects.exists())
        self.assertEqual(publish_offer('ladder', offer).status, AbyssEntry.STATUS_INVITED)

    def test_only_a_sent_offer_can_go(self):
        with self.assertRaisesMessage(AbyssError, 'только отправленное'):
            publish_offer('ladder', create_offer(self.author))
        offer = self._published()
        with self.assertRaisesMessage(AbyssError, 'Уже в Бездне'):
            publish_offer('ladder', offer)
        self.assertEqual(AbyssEntry.objects.count(), 1)

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(AbyssError):
            publish_offer('crossword', self._sent())

    def test_author_hears_only_once_the_abyss_is_public(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._published()
            publish_offer('ladder', self._sent(title='Без согласия'))
        self.assertFalse(Notification.objects.filter(user=self.author).exists())

        with override_settings(ABYSS_PUBLIC=True), self.captureOnCommitCallbacks(execute=True):
            self._published(title='Вторая')
            publish_offer('ladder', self._sent(title='Третья'))
        kinds = sorted(Notification.objects.filter(user=self.author).values_list('kind', flat=True))
        self.assertEqual(kinds, ['offer.abyss', 'offer.abyss_invite'])



class OfferWithdrawTests(AbyssTestBase):
    def test_a_sent_ladder_goes_back_to_drafts(self):
        from games.club.offers.ladder import list_revision_offers

        offer = self._sent(fallback=True)
        self.client.force_login(self.author)
        response = self.client.post('/offers/ladder/{}/withdraw/'.format(offer.pk))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['offer']['can_edit'])
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        # Не «на доработке»: редакторы его больше не видят.
        self.assertIsNone(offer.sent_at)
        self.assertEqual(list_revision_offers(), [])
        self.assertIsNone(entry_for_offer('ladder', offer.pk))
        # Черновик отзывать нечего, а отправить снова можно.
        self.assertEqual(self.client.post('/offers/ladder/{}/withdraw/'.format(offer.pk)).status_code, 400)
        self.assertEqual(send_offer(offer).status, LadderOffer.STATUS_SENT)

    def test_a_decision_forgets_the_abyss_consent(self):
        from games.club.offers.ladder import accept_offer, request_revision

        returned = self._sent(title='Вернули', fallback=True)
        request_revision(returned, admin_note='поправьте')
        self.assertIsNone(entry_for_offer('ladder', returned.pk))
        accepted = self._sent(title='Взяли', fallback=True)
        accept_offer(LadderOffer.objects.get(pk=accepted.pk))
        self.assertIsNone(entry_for_offer('ladder', accepted.pk))

@patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
class AuthorPublishTests(AbyssTestBase):
    def test_new_author_waits_for_a_check(self, send_admin):
        offer = self._draft()
        with self.captureOnCommitCallbacks(execute=True):
            entry = request_publication('ladder', offer, self.author)

        self.assertEqual(entry.status, AbyssEntry.STATUS_PENDING)
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ABYSS)
        text = send_admin.call_args.args[0]
        self.assertIn('в Бездну на проверку', text)
        keyboard = send_admin.call_args.kwargs['reply_markup']['inline_keyboard'][0]
        self.assertEqual(keyboard[0]['callback_data'], 'abyss:publish:{}'.format(entry.pk))

        moderate(entry.pk, approve=True)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_PUBLISHED)

    def test_pending_cap_is_only_for_light_kinds(self, send_admin):
        for n in range(3):
            entry = request_publication('ladder', self._draft(title='Ждёт {}'.format(n)), self.author)
            self.assertEqual(entry.status, AbyssEntry.STATUS_PENDING)

    def test_hidden_entry_goes_back_with_the_note(self, send_admin):
        offer = self._draft()
        entry = request_publication('ladder', offer, self.author)

        moderate(entry.pk, approve=False, note='Подсказки не сходятся')

        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        self.assertEqual(offer.admin_note, 'Подсказки не сходятся')
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_HIDDEN)
        with self.assertRaisesMessage(AbyssError, 'Уже решено'):
            moderate(entry.pk, approve=True)

    def test_trusted_author_is_out_at_once(self, send_admin):
        self._published(title='Первая')
        self.assertFalse(author_is_trusted(self.author))
        self._published(title='Вторая')
        self.assertTrue(author_is_trusted(self.author))

        with self.captureOnCommitCallbacks(execute=True):
            entry = request_publication('ladder', self._draft(title='Третья'), self.author)

        self.assertEqual(entry.status, AbyssEntry.STATUS_PUBLISHED)
        self.assertIn('вышла сразу', send_admin.call_args.args[0])
        self.assertEqual(entry_keyboard(entry)['inline_keyboard'][0][0]['text'], '✖️ Скрыть')

    def test_one_hidden_entry_takes_trust_away(self, send_admin):
        first = self._published(title='Первая')
        self._published(title='Вторая')
        moderate(self._entry(first).pk, approve=False)
        self.assertFalse(author_is_trusted(self.author))

        # Исправил, прислал снова, задание вышло: скрытие всё равно помнится.
        first.refresh_from_db()
        send_offer(first)
        set_fallback('ladder', first, True)
        publish_offer('ladder', LadderOffer.objects.get(pk=first.pk))
        self.assertTrue(self._entry(first).is_published)
        self.assertIsNotNone(self._entry(first).hidden_at)
        self.assertFalse(author_is_trusted(self.author))

    def test_daily_acceptance_counts_towards_trust(self, send_admin):
        for title in ('Первая', 'Вторая'):
            LadderOffer.objects.filter(pk=self._sent(title=title).pk).update(status=LadderOffer.STATUS_ACCEPTED)
        self.assertTrue(author_is_trusted(self.author))

    def test_limits_and_checks(self, send_admin):
        with self.assertRaisesMessage(AbyssError, 'не ваше'):
            request_publication('ladder', self._draft(), self.player)
        placeholder = create_offer(self.author)
        with self.assertRaises(AbyssError):
            request_publication('ladder', placeholder, self.author)

    def test_only_a_draft_can_be_put_in(self, send_admin):
        sent = self._sent(title='Ждёт решения')
        with self.assertRaisesMessage(AbyssError, 'только черновик'):
            request_publication('ladder', sent, self.author)
        LadderOffer.objects.filter(pk=sent.pk).update(status=LadderOffer.STATUS_ACCEPTED)
        with self.assertRaisesMessage(AbyssError, 'только черновик'):
            request_publication('ladder', LadderOffer.objects.get(pk=sent.pk), self.author)

        published = self._published(title='Уже в Бездне')
        published_at = self._entry(published).published_at
        with self.assertRaisesMessage(AbyssError, 'только черновик'):
            request_publication('ladder', published, self.author)
        self.assertEqual(self._entry(published).published_at, published_at)

    def test_consent_hint_only_while_the_offer_waits(self, send_admin):
        from games.abyss.views import offer_row

        offer = self._sent(fallback=True)
        self.assertEqual(offer_row('ladder', offer)['abyss']['status'], AbyssEntry.STATUS_FALLBACK)
        LadderOffer.objects.filter(pk=offer.pk).update(status=LadderOffer.STATUS_ACCEPTED)
        self.assertIsNone(offer_row('ladder', LadderOffer.objects.get(pk=offer.pk))['abyss'])

    def test_author_can_take_a_published_entry_back_and_edit(self, send_admin):
        offer = self._published()
        withdraw('ladder', offer, self.author)
        offer.refresh_from_db()
        self.assertTrue(offer.can_author_edit())
        self.assertEqual(catalog()['rows'], [])


class TelegramTests(AbyssTestBase):
    def test_offer_keyboard_has_the_abyss_for_every_offer_kind(self):
        for kind in ('ladder', 'salad', 'alphabetty', 'censorly', 'cryptic', 'poroshki'):
            rows = offer_keyboard(kind, 7)['inline_keyboard']
            self.assertEqual(rows[1][0]['callback_data'], 'offer:{}.abyss:7'.format(kind))

    @patch(API + '.edit_message_reply_markup')
    @patch(API + '.answer_callback_query')
    def test_offer_button_publishes_or_invites(self, answer, edit_markup):
        handle_offer_callback('ladder.abyss', self._sent(fallback=True).pk, 'cb', 1, 2)
        answer.assert_called_with('cb', '🕳 В Бездне')
        self.assertEqual(edit_markup.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['text'], '🕳 В Бездне')

        handle_offer_callback('ladder.abyss', self._sent(title='Без согласия').pk, 'cb', 1, 3)
        answer.assert_called_with('cb', '🕳 Предложили автору')

    @patch(API + '.edit_message_reply_markup')
    @patch(API + '.answer_callback_query')
    def test_second_tap_says_it_is_already_there(self, answer, edit_markup):
        offer = self._published()
        handle_offer_callback('ladder.abyss', offer.pk, 'cb', 1, 2)
        answer.assert_called_once_with('cb', 'Уже в Бездне', show_alert=True)
        edit_markup.assert_not_called()

    @patch(API + '.send_message')
    @patch(API + '.edit_message_reply_markup')
    @patch(API + '.answer_callback_query')
    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_entry_buttons(self, send_admin, answer, edit_markup, send_message):
        entry = request_publication('ladder', self._draft(), self.author)
        handle_abyss_callback('publish', entry.pk, 'cb', 1, 2)
        answer.assert_called_with('cb', '🕳 В Бездне')
        handle_abyss_callback('publish', entry.pk, 'cb', 1, 2)
        answer.assert_called_with('cb', 'Уже решено: опубликовано', show_alert=True)
        handle_abyss_callback('hide', entry.pk, 'cb', 1, 2)
        answer.assert_called_with('cb', '✖️ Скрыто из Бездны')
        self.assertEqual(self._entry(LadderOffer.objects.get(pk=entry.offer_id)).status, AbyssEntry.STATUS_HIDDEN)

    @patch(API + '.send_message')
    @patch(API + '.edit_message_reply_markup')
    @patch(API + '.answer_callback_query')
    def test_hide_asks_for_a_reason_the_author_sees(self, answer, edit_markup, send_message):
        from games.notifications.catalog import _offer_abyss_hidden_render
        from games.notifications.models import Notification as Note
        from games.ops.telegram.bot.replies import handle_admin_reply

        offer = self._published()
        entry = self._entry(offer)
        with override_settings(ABYSS_PUBLIC=True), self.captureOnCommitCallbacks(execute=True):
            handle_abyss_callback('hide', entry.pk, 'cb', 1, 2)
        prompt = send_message.call_args.args[1]
        self.assertTrue(prompt.startswith('✖️ Скрыто из Бездны: запись #{}'.format(entry.pk)))
        self.assertTrue(send_message.call_args.kwargs['reply_markup']['force_reply'])

        handled = handle_admin_reply({
            'chat': {'id': 1}, 'message_id': 5, 'from': {'id': 99}, 'text': 'Подсказки к третьему слову не сходятся',
            'reply_to_message': {'from': {'is_bot': True}, 'text': prompt},
        })
        self.assertTrue(handled)
        self.assertIn('причину увидит автор', send_message.call_args.args[1])
        offer.refresh_from_db()
        self.assertEqual(offer.admin_note, 'Подсказки к третьему слову не сходятся')
        item = _offer_abyss_hidden_render(Note.objects.get(user=self.author, kind='offer.abyss_hidden'))
        self.assertIn('Подсказки к третьему слову не сходятся', item['body'])

        # Задание уже снова в Бездне: поздний ответ не трогает заметку.
        AbyssEntry.objects.filter(pk=entry.pk).update(status=AbyssEntry.STATUS_PUBLISHED)
        self.assertTrue(handle_admin_reply({
            'chat': {'id': 1}, 'message_id': 6, 'from': {'id': 99}, 'text': 'ещё',
            'reply_to_message': {'from': {'is_bot': True}, 'text': prompt},
        }))
        self.assertIn('причина не сохранена', send_message.call_args.args[1])
        offer.refresh_from_db()
        self.assertEqual(offer.admin_note, 'Подсказки к третьему слову не сходятся')


class AuthorPageTests(AbyssTestBase):
    def setUp(self):
        self.client.force_login(self.author)

    def _send(self, offer, body):
        return self.client.post(
            '/create_ladder/{}/send/'.format(offer.pk), data=json.dumps(body), content_type='application/json',
        )

    def test_consent_is_ignored_while_the_abyss_is_closed(self):
        response = self._send(self._draft(), {'abyss_fallback': True})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AbyssEntry.objects.exists())
        page = self.client.get('/create_ladder/')
        self.assertFalse(page.context['abyss_enabled'])
        self.assertEqual(self.client.post('/abyss/my/ladder/1/publish/').status_code, 404)

    @override_settings(ABYSS_PUBLIC=True)
    def test_send_with_consent_and_the_page_shows_the_state(self):
        offer = self._draft()
        response = self._send(offer, {'abyss_fallback': True})
        self.assertEqual(response.json()['offer']['abyss']['status'], 'fallback')
        self._send(self._draft(title='Вторая'), {})

        page = self.client.get('/create_ladder/')
        self.assertTrue(page.context['abyss_enabled'])
        rows = {row['id']: row for row in page.context['offers_json']}
        self.assertEqual(rows[offer.pk]['abyss']['status'], 'fallback')
        self.assertEqual(len([row for row in rows.values() if row['abyss'] is None]), 1)
        self.assertContains(page, 'abyss_author.js')

    @override_settings(ABYSS_PUBLIC=True)
    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_author_buttons(self, send_admin):
        offer = self._draft()
        url = '/abyss/my/ladder/{}/{{}}/'.format(offer.pk)

        published = self.client.post(url.format('publish')).json()
        self.assertEqual(published['offer']['abyss']['status'], 'pending')
        self.assertEqual(published['offer']['status'], 'abyss')

        withdrawn = self.client.post(url.format('withdraw')).json()
        self.assertEqual(withdrawn['offer']['status'], 'draft')

        refused = self.client.post(url.format('accept'))
        self.assertEqual(refused.status_code, 400)
        self.assertIn('неактуально', refused.json()['error'])
        self.assertEqual(self.client.post(url.format('explode')).status_code, 404)

        other = Client()
        other.force_login(self.player)
        self.assertEqual(other.post(url.format('publish')).status_code, 404)


class CatalogTests(AbyssTestBase):
    def test_wilson_ranks_many_likes_above_a_single_one(self):
        self.assertEqual(wilson_lower_bound(0, 0), 0.0)
        self.assertGreater(wilson_lower_bound(40, 5), wilson_lower_bound(1, 0))
        self.assertGreater(wilson_lower_bound(3, 0), wilson_lower_bound(3, 3))

    def test_rows_sort_filter_and_progress(self):
        liked = self._published(title='Любимая')
        fresh = self._published(title='Свежая')
        voters = [
            _profile(User.objects.create_user('voter{}'.format(n), password='x'), 'V', str(n))
            for n in range(2)
        ]
        for user in [self.player] + voters:
            self._like(liked, user)
            self._complete(liked, user)

        best = catalog(sort=SORT_BEST, user=self.staff)['rows']
        self.assertEqual([row.title for row in best], ['Любимая', 'Свежая'])
        self.assertEqual(best[0].like_percent, 100)
        self.assertEqual(best[0].solves, 3)
        self.assertIsNone(best[1].like_percent)
        self.assertEqual(best[0].author, 'Анна Автор')
        self.assertEqual(best[0].play_url, self._entry(liked).path)
        self.assertNotIn(liked.share_hash, best[0].play_url)

        newest = catalog(sort=SORT_NEW, user=self.staff)['rows']
        self.assertEqual(newest[0].entry_id, self._entry(fresh).pk)

        mine = catalog(hide_solved=True, user=self.player)
        self.assertEqual([row.title for row in mine['rows']], ['Свежая'])
        self.assertEqual(mine['solved_hidden'], 1)
        self.assertEqual(mine['chips'][0]['count'], 2)

    def test_only_finishers_vote_and_the_author_does_not_count(self):
        offer = self._published()
        self._like(offer, self.player)  # лайк до решения
        self._like(offer, self.author)
        self._complete(offer, self.author)
        self._like(offer, self.staff, value=-1)
        self._complete(offer, self.staff)

        row = catalog()['rows'][0]
        self.assertEqual((row.rated_likes, row.rated_dislikes, row.solves), (0, 1, 1))
        # Стрелки — как на странице задания: все голоса, иначе числа не сходятся.
        self.assertEqual((row.likes, row.dislikes), (2, 1))

        self._complete(offer, self.player)
        row = catalog()['rows'][0]
        self.assertEqual((row.rated_likes, row.rated_dislikes, row.solves), (1, 1, 2))
        self.assertEqual((row.likes, row.dislikes), (2, 1))

    def test_anonymous_finishers_vote_too(self):
        offer = self._published()
        self._like(offer, None, anon_key='solved-anon')
        self._complete(offer, None, anon_key='solved-anon')
        self._like(offer, None, value=-1, anon_key='just-looking')

        row = catalog()['rows'][0]
        self.assertEqual((row.rated_likes, row.rated_dislikes), (1, 0))
        self.assertEqual((row.likes, row.dislikes), (1, 1))

    def test_publishing_credits_the_author(self):
        offer = self._published()
        self.assertTrue(offer.task_group.authors.filter(user=self.author).exists())

    def test_the_hub_does_not_offer_authors_their_own_puzzles(self):
        self._published(title='Своя')
        self.assertEqual(hub_teaser(user=self.author), [])
        self.assertEqual([row.title for row in hub_teaser(user=self.player)], ['Своя'])

    @override_settings(ABYSS_CATALOG_CACHE_SECONDS=60)
    def test_shared_rows_are_cached_until_the_catalog_changes(self):
        from django.core.cache import cache

        from games.abyss.catalog import CACHE_KEY

        cache.delete(CACHE_KEY)
        offer = self._published()
        self.assertEqual(len(catalog()['rows']), 1)
        with self.assertNumQueries(3):  # прогресс посетителя и ссылки на профили авторов
            catalog(user=self.player)
        with self.captureOnCommitCallbacks(execute=True):
            withdraw('ladder', offer, self.author)
        self.assertEqual(catalog()['rows'], [])

    def test_next_prefers_the_same_kind_and_skips_solved_and_own(self):
        from games.abyss.catalog import next_entry

        current, solved, other = (self._published(title=t) for t in ('Эта', 'Решённая', 'Другая'))
        self._complete(solved, self.player)
        following = next_entry(self._entry(current).pk, user=self.player)
        self.assertEqual(following.title, 'Другая')
        self._complete(other, self.player)
        self.assertIsNone(next_entry(self._entry(current).pk, user=self.player))
        self.assertIsNone(next_entry(self._entry(current).pk, user=self.author))

    def test_new_puzzles_rank_above_clearly_bad_ones(self):
        bad = self._published(title='Неудачная')
        self._published(title='Новая')
        for n in range(6):
            user = User.objects.create_user('bad{}'.format(n), password='x')
            self._like(bad, user, value=1 if n == 0 else -1)
            self._complete(bad, user)
        self.assertEqual([row.title for row in catalog(sort=SORT_BEST)['rows']], ['Новая', 'Неудачная'])

    def test_author_sees_how_players_take_the_puzzle(self):
        from games.abyss.views import offer_row

        offer = self._published()
        state = offer_row('ladder', offer)['abyss']
        self.assertEqual(state['hint'], 'Пока никто не решил.')
        # Ссылки строки автора: само задание по номеру и его таблица.
        self.assertEqual((state['path'], state['results_url']), ('/abyss/ladder/b-1/', '/abyss/ladder/b-1/results/'))
        voters = [User.objects.create_user('fan{}'.format(n), password='x') for n in range(3)]
        for user in voters:
            self._like(offer, user)
            self._complete(offer, user)
        self.assertEqual(offer_row('ladder', offer)['abyss']['hint'], 'Решили: 3. Лайков 100% из 3 голосов.')

    def test_hub_teaser_mixes_random_best_with_three_newest(self):
        from datetime import timedelta

        from django.utils import timezone

        offers = [self._published(title='№{}'.format(n)) for n in range(10)]
        start = timezone.now() - timedelta(hours=20)
        for n, offer in enumerate(offers):
            AbyssEntry.objects.filter(offer_id=offer.pk).update(published_at=start + timedelta(hours=n))
        moment = timezone.now()
        titles = [row.title for row in hub_teaser(user=self.player, now=moment)]
        self.assertEqual(len(titles), 5)
        self.assertEqual(titles[2:], ['№9', '№8', '№7'])
        # Голосов нет — «лучшие» по свежести: №6…№1 в пуле, №0 за его краем.
        self.assertTrue(set(titles[:2]) <= {'№{}'.format(n) for n in range(1, 7)})
        self.assertEqual(titles, [row.title for row in hub_teaser(user=self.player, now=moment)])
        seen = set()
        for hour in range(48):
            seen.update(row.title for row in hub_teaser(user=self.player, now=moment + timedelta(hours=hour))[:2])
        self.assertGreater(len(seen), 2)

    def test_only_published_entries_are_listed(self):
        offer = self._published()
        publish_offer('ladder', self._sent(title='Приглашение'))
        AbyssEntry.objects.filter(offer_id=offer.pk).update(status=AbyssEntry.STATUS_HIDDEN)
        self.assertEqual(catalog()['rows'], [])

    def test_hub_teaser_keeps_the_newest_and_skips_solved(self):
        offers = [self._published(title='№{}'.format(n)) for n in range(4)]
        self._complete(offers[3], self.player)
        titles = [row.title for row in hub_teaser(user=self.player)]
        self.assertEqual(len(titles), 3)
        self.assertNotIn('№3', titles)
        self.assertIn('№2', titles)

    def test_new_means_published_in_the_last_days_not_unvoted(self):
        from datetime import timedelta

        from django.core.cache import cache
        from django.utils import timezone

        fresh = self._published(title='Свежая')
        old = self._published(title='Старая')
        AbyssEntry.objects.filter(offer_id=old.pk).update(published_at=timezone.now() - timedelta(days=10))
        cache.clear()
        by_title = {row.title: row for row in catalog(user=self.staff)['rows']}
        self.assertTrue(by_title['Свежая'].is_new)
        self.assertFalse(by_title['Старая'].is_new)
        self.assertEqual(by_title['Старая'].votes, 0)
        # «новое» по дате, а голоса — стрелками рядом, даже у свежего.
        self._like(fresh, self.player)
        self._complete(fresh, self.player)
        cache.clear()
        page = Client()
        page.force_login(self.staff)
        html = page.get('/abyss/').content.decode()
        self.assertEqual(html.count('task-stat--new'), 1)
        self.assertIn('aria-label="Лайков: 1, дизлайков: 0"', html)


class LadderTitleTests(AbyssTestBase):
    def test_untitled_ladder_is_named_by_its_first_and_last_words(self):
        self._published(title='')
        self.assertEqual(catalog()['rows'][0].title, 'От КОТ до РОД')

    def test_description_is_not_the_title(self):
        self._published(title='Столицы наоборот')
        self.assertEqual(catalog()['rows'][0].title, 'Столицы наоборот')
        self._published(title='')
        self.assertNotIn('Описание перед лесенкой', [row.title for row in catalog()['rows']])


class VisibilityTests(AbyssTestBase):
    def test_page_is_staff_only_until_launch(self):
        self._published()
        self.assertEqual(Client().get('/abyss/').status_code, 404)
        player = Client()
        player.force_login(self.player)
        self.assertEqual(player.get('/abyss/').status_code, 404)

        staff = Client()
        staff.force_login(self.staff)
        page = staff.get('/abyss/')
        self.assertContains(page, 'Столицы наоборот')
        self.assertContains(page, 'видят только staff')
        self.assertContains(page, 'href="/abyss/"')  # пункт меню

    @override_settings(ABYSS_PUBLIC=True)
    def test_public_page_for_everyone(self):
        self._published()
        page = Client().get('/abyss/?sort=new&solved=1')
        self.assertContains(page, 'Столицы наоборот')
        self.assertNotContains(page, 'видят только staff')

    def test_hub_card_context(self):
        from games.site.pages.hub.pages import _hub_abyss_context

        request = RequestFactory().get('/')
        request.user = self.player
        self.assertEqual(_hub_abyss_context(request), {'show_abyss': False})
        request.user = self.staff
        self.assertTrue(_hub_abyss_context(request)['show_abyss'])
        with override_settings(ABYSS_PUBLIC=True):
            request.user = self.player
            self.assertFalse(_hub_abyss_context(request)['show_abyss'])
            self._published()
            context = _hub_abyss_context(request)
        self.assertTrue(context['show_abyss'])
        self.assertEqual(context['abyss_teaser'][0].title, 'Столицы наоборот')


class PlayPageTests(AbyssTestBase):
    def _page(self, offer, user):
        client = Client()
        client.force_login(user)
        return client.get('/ladder/{}/'.format(offer.share_hash))

    def test_plaque_and_next_for_staff_while_hidden(self):
        offer = self._published(title='Эта')
        self._published(title='Следующая')
        page = self._page(offer, self.staff)
        self.assertContains(page, 'data-abyss-plaque')
        self.assertContains(page, 'Из Бездны')
        self.assertContains(page, 'Выложено без редактуры.')
        self.assertContains(page, 'Следующее из Бездны')
        self.assertRegex(page.content.decode(), r'Лесенка №Б-\d+: Следующая')
        self.assertEqual(page.context['back_url'], '/abyss/')

        self.assertNotContains(self._page(offer, self.player), 'data-abyss-plaque')

    @override_settings(ABYSS_PUBLIC=True)
    def test_author_keeps_their_back_link_and_drafts_have_no_plaque(self):
        offer = self._published()
        page = self._page(offer, self.author)
        self.assertContains(page, 'data-abyss-plaque')
        self.assertEqual(page.context['back_url'], '/create_ladder/')
        self.assertContains(page, 'Вся Бездна')  # своё не предлагаем, больше нечего

        self.assertNotContains(self._page(self._draft(title='Черновик'), self.player), 'data-abyss-plaque')


class PublishCommandTests(AbyssTestBase):
    def test_dry_run_then_apply(self):
        consented = self._sent(fallback=True)
        asked = self._sent(title='Без согласия')
        out = StringIO()
        call_command('abyss_publish', 'ladder', str(consented.pk), str(asked.pk), stdout=out)
        self.assertEqual(AbyssEntry.objects.filter(status=AbyssEntry.STATUS_PUBLISHED).count(), 0)

        call_command('abyss_publish', 'ladder', str(consented.pk), str(asked.pk), '--apply', stdout=out)
        call_command('abyss_publish', 'ladder', str(consented.pk), '--apply', stdout=out)

        self.assertEqual(self._entry(consented).status, AbyssEntry.STATUS_PUBLISHED)
        self.assertEqual(self._entry(asked).status, AbyssEntry.STATUS_INVITED)
        self.assertIn('Бездну предложили автору', out.getvalue())
        self.assertIn('Уже в Бездне', out.getvalue())


class NotifyAuthorsCommandTests(AbyssTestBase):
    def test_launch_notifications_once(self):
        self._published()
        publish_offer('ladder', self._sent(title='Без согласия'))
        out = StringIO()
        call_command('abyss_notify_authors', stdout=out)
        self.assertFalse(Notification.objects.exists())
        with self.assertRaisesMessage(Exception, 'ABYSS_PUBLIC'):
            call_command('abyss_notify_authors', '--apply', stdout=out)

        with override_settings(ABYSS_PUBLIC=True):
            call_command('abyss_notify_authors', '--apply', stdout=out)
            call_command('abyss_notify_authors', '--apply', stdout=out)
        kinds = sorted(Notification.objects.filter(user=self.author).values_list('kind', flat=True))
        self.assertEqual(kinds, ['offer.abyss', 'offer.abyss_invite'])



class ComplaintTests(AbyssTestBase):
    def _report(self, offer, *, user=None, anon_key=None):
        from games.models import BugReport

        return BugReport.objects.create(
            task=Task.objects.get(task_group=offer.task_group, number='1'), game=self.game,
            user=user, anon_key=anon_key, text='Ответ не подходит к подсказке',
        )

    @patch('games.ops.telegram.bot.notify.send_admin_message_result', return_value={'message_id': 7})
    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_three_players_take_the_puzzle_out_of_the_lists(self, send_admin, send_report):
        offer = self._published()
        with self.captureOnCommitCallbacks(execute=True):
            self._report(offer, user=self.player)
        keyboard = send_report.call_args.kwargs['reply_markup']['inline_keyboard']
        self.assertEqual(keyboard[-1][0]['callback_data'], 'abyss:hide:{}'.format(self._entry(offer).pk))
        self.assertIn('Задание из Бездны', send_report.call_args.args[0])

        with self.captureOnCommitCallbacks(execute=True):
            self._report(offer, user=self.player)  # тот же игрок
            self._report(offer, user=self.author)  # автор не в счёт
            self._report(offer, anon_key='anon-1')
        self.assertTrue(self._entry(offer).is_published)
        send_admin.assert_not_called()

        with self.captureOnCommitCallbacks(execute=True):
            self._report(offer, user=self.staff)
        entry = self._entry(offer)
        self.assertEqual(entry.status, AbyssEntry.STATUS_HELD)
        self.assertEqual(catalog()['rows'], [])
        self.assertIn('пока не в списках Бездны', send_admin.call_args.args[0])
        buttons = [b['callback_data'] for b in entry_keyboard(entry)['inline_keyboard'][0]]
        self.assertEqual(buttons, ['abyss:publish:{}'.format(entry.pk), 'abyss:hide:{}'.format(entry.pk)])

        # Вернули: старые жалобы больше не считаются, дата публикации та же.
        published_at = entry.published_at
        moderate(entry.pk, approve=True)
        entry.refresh_from_db()
        self.assertTrue(entry.is_published)
        self.assertEqual(entry.published_at, published_at)
        with self.captureOnCommitCallbacks(execute=True):
            self._report(offer, anon_key='anon-2')
        self.assertTrue(self._entry(offer).is_published)

    @patch('games.ops.telegram.bot.notify.send_admin_message_result', return_value={'message_id': 7})
    def test_hiding_closes_the_complaints(self, send_report):
        from games.models import BugReport

        offer = self._published()
        report = self._report(offer, user=self.player)
        moderate(self._entry(offer).pk, approve=False)
        report.refresh_from_db()
        self.assertEqual(report.status, BugReport.STATUS_REVIEWED)
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)

    def test_anonymous_complaints_count_as_one(self):
        from games.abyss.service import complaint_reporters

        offer = self._published()
        for n in range(4):
            self._report(offer, anon_key='anon-{}'.format(n))
        self.assertEqual(complaint_reporters(self._entry(offer)), 1)
        self.assertTrue(self._entry(offer).is_published)

    def test_author_can_take_a_held_puzzle_back(self):
        offer = self._published()
        AbyssEntry.objects.filter(pk=self._entry(offer).pk).update(status=AbyssEntry.STATUS_HELD)
        withdraw('ladder', offer, self.author)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_WITHDRAWN)


class SinkAndRateTests(AbyssTestBase):
    def _voters(self, count, value):
        for n in range(count):
            user = User.objects.create_user('v{}_{}'.format(value, n), password='x')
            yield user

    def test_heavily_disliked_puzzle_sinks(self):
        offer = self._published(title='Тонет')
        self._published(title='Держится')
        for user in self._voters(8, -1):
            self._like(offer, user, value=-1)
            self._complete(offer, user)

        rows = catalog()
        self.assertEqual([row.title for row in rows['rows']], ['Держится'])
        self.assertEqual([row.title for row in rows['sunk_rows']], ['Тонет'])
        self.assertEqual(rows['total'], 1)
        self.assertNotIn('Тонет', [row.title for row in hub_teaser(user=self.player)])

        staff = Client()
        staff.force_login(self.staff)
        page = staff.get('/abyss/?kind=ladder&sort=new')
        self.assertContains(page, 'Утонувшие (1)')
        self.assertNotContains(page, 'data-abyss-sunk open')
        # Раскрытый блок не убирает остальные задания, а фильтры его не сворачивают.
        opened = staff.get('/abyss/?kind=ladder&sort=best&sunk=1')
        self.assertContains(opened, 'data-abyss-sunk open')
        self.assertContains(opened, 'Держится')
        self.assertContains(opened, 'href="?sunk=1&amp;kind=salad&amp;sort=best"')
        # В типе без утонувших блока нет.
        for query in ('?kind=salad', '?kind=salad&sunk=1'):
            self.assertNotContains(staff.get('/abyss/' + query), 'Утонувшие (')

    def test_kind_with_only_sunk_puzzles_says_so(self):
        offer = self._published(title='Тонет')
        for user in self._voters(8, -1):
            self._like(offer, user, value=-1)
            self._complete(offer, user)
        staff = Client()
        staff.force_login(self.staff)
        page = staff.get('/abyss/?kind=ladder')
        self.assertContains(page, 'Здесь остались только утонувшие задания')
        self.assertContains(page, 'Утонувшие (1)')

    def test_few_dislikes_do_not_sink(self):
        offer = self._published()
        for user in self._voters(7, -1):
            self._like(offer, user, value=-1)
            self._complete(offer, user)
        self.assertEqual(len(catalog()['rows']), 1)

    def test_solve_rate_needs_enough_starts(self):
        from games.models import PlayerStartedGame

        offer = self._published()
        instance = game_instance_id_for_task_group(self.game, offer.task_group)
        for n in range(5):
            PlayerStartedGame.objects.create(
                anon_key='a{}'.format(n), game=self.game, task_group=offer.task_group,
                game_kind='ladder', game_instance_id=instance,
            )
        self._complete(offer, self.player)
        row = catalog()['rows'][0]
        self.assertEqual((row.solves, row.starts, row.solve_percent), (1, 5, 20))

    @override_settings(ABYSS_PUBLIC=True)
    def test_solves_read_n_of_m_at_any_count(self):
        from games.models import PlayerStartedGame

        offer = self._published()
        instance = game_instance_id_for_task_group(self.game, offer.task_group)
        PlayerStartedGame.objects.create(
            anon_key='a', game=self.game, task_group=offer.task_group,
            game_kind='ladder', game_instance_id=instance,
        )
        self._complete(offer, self.player)
        row = catalog()['rows'][0]
        self.assertEqual((row.solves, row.solve_starts, row.solve_percent), (1, 1, None))
        html = self.client.get('/abyss/').content.decode()
        self.assertIn('1 из 1', html)


class DifficultyTests(AbyssTestBase):
    """Сложность по шкале ежедневных, видна после пяти решивших (автор не в счёт)."""

    def _solve(self, offer, *, anon_key=None, user=None, when=None):
        from datetime import timedelta

        from django.utils import timezone

        from games.models import Attempt

        task = Task.objects.get(task_group=offer.task_group, number='1')
        when = when or timezone.now() - timedelta(hours=2)
        for status, offset in (('Partial', 0), ('Ok', 90)):
            attempt = Attempt.manager.create(
                anon_key=anon_key, user=user, task=task, game=self.game,
                task_revision=task.attempt_revision, text='x', status=status, points=0,
            )
            Attempt.manager.filter(pk=attempt.pk).update(time=when + timedelta(seconds=offset))

    @override_settings(ABYSS_PUBLIC=True, ABYSS_CATALOG_CACHE_SECONDS=0)
    def test_badge_appears_after_five_solvers_against_the_dailies(self):
        from datetime import timedelta

        from django.utils import timezone

        from games.abyss.difficulty import mark_dirty, refresh_due
        from games.models import DailyDifficultyActorResult

        offer = self._published()
        self._solve(offer, user=self.author)
        for n in range(4):
            self._solve(offer, anon_key='solver{}'.format(n))
        self.assertEqual(refresh_due(), 1)
        entry = self._entry(offer)
        self.assertEqual(entry.difficulty['metrics']['completed_n'], 4)
        self.assertFalse(entry.difficulty['is_visible'])
        self.assertIsNone(catalog()['rows'][0].difficulty)

        self._solve(offer, anon_key='solver4')
        mark_dirty(offer.task_group_id)
        self.assertEqual(refresh_due(now=timezone.now() + timedelta(minutes=2)), 1)
        entry = self._entry(offer)
        self.assertTrue(entry.difficulty['is_visible'])
        self.assertFalse(entry.difficulty_dirty)
        badge = catalog()['rows'][0].difficulty
        self.assertIn(badge['stars'], range(1, 6))
        self.assertIn('new-difficulty', self.client.get('/abyss/').content.decode())
        # Задания Бездны не попадают в базу ежедневных.
        self.assertFalse(DailyDifficultyActorResult.objects.exists())

    def test_clean_entry_is_not_recalculated(self):
        from games.abyss.difficulty import refresh_due

        self._published()
        self.assertEqual(refresh_due(), 1)
        self.assertEqual(refresh_due(), 0)


class SolveMilestoneTests(AbyssTestBase):
    def _solves(self, offer):
        return list(
            Notification.objects.filter(user=self.author, kind='offer.abyss_solves').values_list('payload', flat=True)
        )

    def test_quiet_until_the_abyss_is_public(self):
        offer = self._published()
        with self.captureOnCommitCallbacks(execute=True):
            self._complete(offer, self.player)
        self.assertEqual(self._solves(offer), [])

    @override_settings(ABYSS_PUBLIC=True)
    def test_first_solve_is_announced_once(self):
        from games.notifications.catalog import _offer_abyss_solves_render

        offer = self._published()
        with self.captureOnCommitCallbacks(execute=True):
            self._complete(offer, self.author)
        self.assertEqual(self._solves(offer), [])
        with self.captureOnCommitCallbacks(execute=True):
            self._complete(offer, self.player)
            self._complete(offer, self.staff)
        payloads = self._solves(offer)
        self.assertEqual([p['solves'] for p in payloads], [1])
        item = _offer_abyss_solves_render(Notification.objects.get(kind='offer.abyss_solves'))
        self.assertEqual(item['title'], 'Вашу лесенку в Бездне решили впервые')
        # Автор смотрит, кто решил: ссылка на таблицу результатов задания.
        self.assertEqual(item['url'], '/abyss/ladder/b-1/results/')


class NavDotTests(AbyssTestBase):
    @override_settings(DAILY_FRESH_DOTS_ENABLED=True)
    def test_nav_item_carries_the_latest_publication(self):
        staff = Client()
        staff.force_login(self.staff)
        self.assertContains(staff.get('/abyss/'), 'data-abyss-latest=""')
        self._published()
        latest = self._entry(LadderOffer.objects.get()).published_at
        self.assertContains(staff.get('/abyss/'), 'data-abyss-latest="{}"'.format(
            latest.strftime('%Y-%m-%dT%H:%M:%S'),
        ))

    @override_settings(DAILY_FRESH_DOTS_ENABLED=False)
    def test_no_dot_while_blue_dots_are_off(self):
        staff = Client()
        staff.force_login(self.staff)
        self._published()
        self.assertContains(staff.get('/abyss/'), 'data-abyss-latest=""')


class AlphabettyTests(AbyssTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        cls.alphabetty_game = _ensure_alphabetty_game()

    def _word_draft(self, word='БЛЯМБУРГЕТОНИК', user=None):
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.models import AlphabettyOffer

        offer = create_ab(user or self.author)
        update_ab(offer, word=word)
        return AlphabettyOffer.objects.get(pk=offer.pk)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_alphabetty_goes_in_without_spoiling_the_word(self, send_admin):
        from games.models import AlphabettyOffer

        offer = self._word_draft()
        with self.captureOnCommitCallbacks(execute=True):
            entry = request_publication('alphabetty', offer, self.author)
        self.assertEqual(entry.status, AbyssEntry.STATUS_PENDING)
        self.assertEqual(AlphabettyOffer.objects.get(pk=offer.pk).status, AlphabettyOffer.STATUS_ABYSS)
        self.assertIn('Алфавитка в Бездну на проверку', send_admin.call_args.args[0])
        moderate(entry.pk, approve=True)

        row = catalog()['rows'][0]
        self.assertEqual((row.kind, row.title, row.kind_label), ('alphabetty', '', 'Алфавитка'))
        self.assertEqual(row.play_url, '/abyss/alphabetty/b-1/')
        staff = Client()
        staff.force_login(self.staff)
        page = staff.get('/abyss/').content.decode()
        self.assertIn('<a class="abyss-row__title" href="/abyss/alphabetty/b-1/">Алфавитка №Б-1</a>', page)
        self.assertNotIn('<span>№Б-1</span>', page)
        self.assertIn('Анна Автор', page)
        self.assertNotIn('БЛЯМБУРГЕТОНИК', page)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_new_author_has_at_most_two_alphabetty_waiting(self, send_admin):
        for word in ('БЛЯМБУРГЕТОНИК', 'КОТОФЕЙ'):
            request_publication('alphabetty', self._word_draft(word=word), self.author)
        with self.assertRaisesMessage(AbyssError, 'Дождитесь'):
            request_publication('alphabetty', self._word_draft(word='СОБАКЕНЦИЯ'), self.author)

    def test_a_placeholder_word_is_refused(self):
        from games.club.offers.alphabetty import create_offer as create_ab

        with self.assertRaises(AbyssError):
            request_publication('alphabetty', create_ab(self.author), self.author)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_weekly_limit_for_an_easy_kind(self, send_admin):
        words = ['СЛОВОА', 'СЛОВОБ', 'СЛОВОВ', 'СЛОВОГ']
        entries = [
            request_publication('alphabetty', self._word_draft(w, user=self.staff), self.staff) for w in words[:2]
        ]
        moderate(entries[0].pk, approve=True)
        # Третья вышла и снята: лимит она всё равно расходует, четвёртая ждёт.
        offer = self._word_draft(words[2], user=self.staff)
        moderate(request_publication('alphabetty', offer, self.staff).pk, approve=True)
        withdraw('alphabetty', offer, self.staff)
        with self.assertRaisesMessage(AbyssError, 'не больше 3'):
            request_publication('alphabetty', self._word_draft(words[3], user=self.staff), self.staff)
        from games.abyss.service import quota_text

        # Ждущая проверки не знает, когда освободится; вышедшие освобождают место через неделю.
        self.assertIn('исчерпан', quota_text('alphabetty', self.staff))
        self.assertIn('Следующее можно будет выложить', quota_text('alphabetty', self.staff))
        # Лесенки лимитом не ограничены.
        from games.abyss.kinds import get_kind

        self.assertIsNone(get_kind('ladder').weekly_limit)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_what_the_moderator_put_in_does_not_use_the_authors_limit(self, send_admin):
        from games.abyss.service import quota_text
        from games.club.offers.alphabetty import send_offer as send_ab

        for word in ('СЛОВОА', 'СЛОВОБ', 'СЛОВОВ'):
            offer = send_ab(self._word_draft(word, user=self.staff))
            set_fallback('alphabetty', offer, True)
            publish_offer('alphabetty', offer)
        self.assertEqual(quota_text('alphabetty', self.staff), 'Сами вы можете выложить в Бездну ещё 3 из 3 за неделю.')
        request_publication('alphabetty', self._word_draft('СЛОВОГ', user=self.staff), self.staff)

        self.client.force_login(self.staff)
        self.assertContains(self.client.get('/create_alphabetty/'), 'ещё 2 из 3')

    def test_admin_chat_offers_the_abyss_for_alphabetty(self):
        rows = offer_keyboard('alphabetty', 5)['inline_keyboard']
        self.assertEqual(rows[1][0]['callback_data'], 'offer:alphabetty.abyss:5')

    def test_send_with_consent_and_the_play_page(self):
        offer = self._word_draft(user=self.staff)
        self.client.force_login(self.staff)
        response = self.client.post(
            '/create_alphabetty/{}/send/'.format(offer.pk),
            data=json.dumps({'abyss_fallback': True}), content_type='application/json',
        )
        self.assertEqual(response.json()['offer']['abyss']['status'], AbyssEntry.STATUS_FALLBACK)
        publish_offer('alphabetty', offer)

        page = Client()
        page.force_login(self.player)
        with override_settings(ABYSS_PUBLIC=True):
            html = page.get('/alphabetty/{}/'.format(offer.share_hash))
        self.assertContains(html, 'data-abyss-plaque')
        self.assertEqual(html.context['back_url'], '/abyss/')


class CensorlyTests(AbyssTestBase):
    def _party(self, title='Москва'):
        from games.models import RandomCensorlyGame
        from games.tests.test_censorly import _make_puzzle_task

        _game, _task, share_hash, _puzzle = _make_puzzle_task(title=title)
        return RandomCensorlyGame.objects.get(share_hash=share_hash)

    def _offer(self, party=None, user=None):
        from games.club.offers.censorly import create_offer as create_cz, send_offer

        return send_offer(create_cz(user or self.author, party or self._party()))

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_a_sent_or_passed_over_article_goes_in_with_its_title_closed(self, send_admin):
        from games.models import CensorlyOffer

        offer = self._offer()
        self.assertEqual(offer.status, CensorlyOffer.STATUS_SENT)
        entry = request_publication('censorly', offer, self.author)
        self.assertEqual(entry.task_group_id, offer.party.task_group_id)
        moderate(entry.pk, approve=True)
        self.assertEqual(CensorlyOffer.objects.get(pk=offer.pk).status, CensorlyOffer.STATUS_ABYSS)

        row = catalog()['rows'][0]
        # Название статьи — ответ: в каталоге оно закрыто, как в начале игры.
        self.assertEqual((row.kind, row.title), ('censorly', '█████а'))
        self.assertEqual(row.play_url, '/abyss/censorly/b-1/')
        staff = Client()
        staff.force_login(self.staff)
        self.assertNotIn('Москва', staff.get('/abyss/').content.decode())

        # Снятая становится «не выбранной» — её можно выложить снова.
        withdraw('censorly', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.status, CensorlyOffer.STATUS_REJECTED)
        self.assertEqual(request_publication('censorly', offer, self.author).status, AbyssEntry.STATUS_PENDING)

    def test_withdrawn_before_the_check_goes_back_to_the_editors(self):
        from games.models import CensorlyOffer

        offer = self._offer()
        request_publication('censorly', offer, self.author)
        withdraw('censorly', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.status, CensorlyOffer.STATUS_SENT)

    def test_withdrawn_after_going_out_is_labelled_so(self):
        from games.abyss.views import offer_row
        from games.models import CensorlyOffer

        offer = self._offer()
        moderate(request_publication('censorly', offer, self.author).pk, approve=True)
        withdraw('censorly', offer, self.author)
        offer = CensorlyOffer.objects.get(pk=offer.pk)
        self.assertEqual(offer.status, CensorlyOffer.STATUS_REJECTED)
        self.assertEqual(offer_row('censorly', offer)['status_label'], 'Снято из Бездны')

    def test_author_withdraws_a_sent_offer_back_to_a_draft(self):
        from games.console.games.censorly import CensorlySupportError, accept_censorly_offer
        from games.models import CensorlyOffer

        offer = self._offer()
        set_fallback('censorly', offer, True)
        CensorlyOffer.objects.filter(pk=offer.pk).update(admin_message_id=55)
        url = '/offers/censorly/{}/withdraw/'.format(offer.pk)
        stranger = Client()
        stranger.force_login(self.player)
        self.assertEqual(stranger.post(url).status_code, 400)

        self.client.force_login(self.author)
        with patch('games.ops.telegram.transport.api.edit_message_reply_markup', return_value=True) as edit, \
                patch('games.ops.telegram.transport.config.telegram_admin_configured', return_value=True), \
                patch('games.ops.telegram.transport.config.admin_chat_id', return_value='-100'), \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['offer']['status_label'], 'Черновик')
        offer.refresh_from_db()
        self.assertEqual((offer.status, offer.admin_message_id), (CensorlyOffer.STATUS_DRAFT, None))
        # Кнопки решения в админ-чате гаснут.
        self.assertEqual(edit.call_args.args[:2], ('-100', 55))
        self.assertIn('Автор отозвал', json.dumps(edit.call_args.kwargs['reply_markup'], ensure_ascii=False))
        # Согласие на Бездну уходит вместе с предложением, редактор его уже не примет.
        self.assertIsNone(entry_for_offer('censorly', offer.pk))
        with self.assertRaisesMessage(CensorlySupportError, 'уже обработано'):
            accept_censorly_offer(offer.pk)
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertEqual(self.client.post('/offers/nope/1/withdraw/').status_code, 404)

        # Черновик можно выложить в Бездну самому, снятый до проверки снова черновик.
        request_publication('censorly', offer, self.author)
        withdraw('censorly', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.status, CensorlyOffer.STATUS_DRAFT)

    def test_a_draft_is_not_shown_to_the_editors(self):
        from games.club.offers.censorly import create_offer as create_cz
        from games.console.games.censorly import list_censorly_offers

        draft = create_cz(self.author, self._party())
        self.assertEqual(list_censorly_offers(), [])
        with self.assertRaisesMessage(AbyssError, 'только отправленное'):
            publish_offer('censorly', draft)

    def test_one_article_lies_in_the_abyss_once(self):
        party = self._party()
        first = self._offer(party)
        second = self._offer(party, user=self.player)
        publish_offer('censorly', first)
        with self.assertRaisesMessage(AbyssError, 'уже в Бездне'):
            publish_offer('censorly', second)

    def test_an_article_in_the_abyss_is_not_accepted_for_the_dailies(self):
        from games.console.games.censorly import CensorlySupportError, accept_censorly_offer

        party = self._party()
        other = self._offer(party, user=self.player)
        publish_offer('censorly', self._offer(party))
        with self.assertRaisesMessage(CensorlySupportError, 'уже в Бездне'):
            accept_censorly_offer(other.pk)

    def test_moderator_cannot_put_in_an_article_from_the_schedule(self):
        from games.models import GameTaskGroup

        offer = self._offer()
        GameTaskGroup.objects.filter(game_id='censorly', task_group=offer.party.task_group).update(number='7')
        with self.assertRaisesMessage(AbyssError, 'уже стоит в ежедневных'):
            publish_offer('censorly', offer)

    def test_an_article_in_the_daily_schedule_stays_out(self):
        from games.models import GameTaskGroup

        offer = self._offer()
        # Принятая в расписание партия получает номер выпуска вместо своего хеша.
        GameTaskGroup.objects.filter(game_id='censorly', task_group=offer.party.task_group).update(number='7')
        with self.assertRaisesMessage(AbyssError, 'уже стоит в ежедневных'):
            request_publication('censorly', offer, self.author)

    def test_accepted_offer_cannot_be_put_in(self):
        from games.models import CensorlyOffer

        offer = self._offer()
        CensorlyOffer.objects.filter(pk=offer.pk).update(status=CensorlyOffer.STATUS_ACCEPTED)
        with self.assertRaisesMessage(AbyssError, 'уже нельзя'):
            request_publication('censorly', CensorlyOffer.objects.get(pk=offer.pk), self.author)

    def test_create_with_consent_and_the_play_page(self):
        party = self._party()
        self.client.force_login(self.staff)
        with patch('games.site.views.offers.censorly.create_from_title', return_value=party), \
                patch('games.site.views.offers.censorly.article_redirect_titles', return_value=[]):
            response = self.client.post(
                '/create_censorly/create/', data=json.dumps({'title': 'Москва'}),
                content_type='application/json',
            )
        offer_json = response.json()['offer']
        # Сначала черновик: автор смотрит партию, согласие на Бездну спрашивают при отправке.
        self.assertEqual((offer_json['status'], offer_json['abyss']), ('draft', None))
        response = self.client.post(
            '/create_censorly/{}/send/'.format(offer_json['id']), data=json.dumps({'abyss_fallback': True}),
            content_type='application/json',
        )
        offer_json = response.json()['offer']
        self.assertEqual(offer_json['status'], 'sent')
        self.assertEqual(offer_json['abyss']['status'], AbyssEntry.STATUS_FALLBACK)
        self.assertEqual(self.client.post('/create_censorly/{}/send/'.format(offer_json['id'])).status_code, 400)
        from games.models import CensorlyOffer

        publish_offer('censorly', CensorlyOffer.objects.get(pk=offer_json['id']))
        from games.models import Game

        Game.objects.filter(id='censorly').update(is_ready=True)
        page = Client()
        page.force_login(self.player)
        with override_settings(ABYSS_PUBLIC=True):
            html = page.get(party.play_url())
        self.assertContains(html, 'data-abyss-plaque')
        self.assertEqual(html.context['back_url'], '/abyss/')


class CrypticTests(AbyssTestBase):
    def setUp(self):
        from games.tests.test_advent import _cryptic_game

        _cryptic_game(start='2020-12-04T00:00:00+03:00')

    def _offer(self, **fields):
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_cryptic_offers import FIELDS

        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        return CrypticOffer.objects.create(
            user=self.author, share_hash=allocate_share_hash(), **{**values, **fields},
        )

    def test_publishing_builds_a_task_that_plays_and_records(self):
        from games.models import Attempt, CrypticOffer, GameTaskGroup
        from games.tests.test_cryptic_offers import CLUE

        offer = self._offer()
        entry = request_publication('cryptic', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.status, CrypticOffer.STATUS_ABYSS)
        self.assertIsNotNone(offer.task_group_id)
        self.assertEqual(entry.task_group_id, offer.task_group_id)
        # Задание без места в расписании.
        self.assertFalse(GameTaskGroup.objects.filter(task_group_id=offer.task_group_id).exists())
        moderate(entry.pk, approve=True)

        row = catalog()['rows'][0]
        self.assertEqual((row.kind, row.title), ('cryptic', CLUE))
        self.assertEqual(row.play_url, '/abyss/cryptic/b-1/')

        page = Client()
        page.force_login(self.player)
        with override_settings(ABYSS_PUBLIC=True):
            html = page.get(offer.play_url())
            self.assertContains(html, CLUE)
            self.assertContains(html, 'data-abyss-plaque')
            self.assertNotContains(html, 'клоп')
            self.assertEqual(html.context['back_url'], '/abyss/')
            task = Task.objects.get(task_group_id=offer.task_group_id)
            page.post('/send_attempt/{}/'.format(task.pk), {'text': 'блоха', 'game_id': 'cryptic'})
            page.post('/send_attempt/{}/'.format(task.pk), {'text': 'клоп', 'game_id': 'cryptic'})
        self.assertEqual(Attempt.manager.filter(task=task, user=self.player).count(), 2)
        self.assertTrue(Attempt.manager.filter(task=task, user=self.player, status='Ok').exists())
        # Решение — законченная игра: от неё зависят решившие, голоса и вехи автора.
        self.assertTrue(PlayerCompletedGame.objects.filter(
            task_group_id=offer.task_group_id, user=self.player,
        ).exists())
        self.assertEqual(catalog(user=self.player, hide_solved=False)['rows'][0].solves, 1)
        liked = page.post(
            '/like-dislike/{}/'.format(task.pk), data={'likes': '1', 'dislikes': '0', 'game_id': 'cryptic'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(liked.status_code, 200)
        self.assertEqual(catalog(user=self.player, hide_solved=False)['rows'][0].likes, 1)

    def test_the_timer_starts_by_number_and_by_hash(self):
        import json
        from uuid import uuid4

        offer = self._offer()
        moderate(request_publication('cryptic', offer, self.author).pk, approve=True)
        offer.refresh_from_db()
        page = Client()
        page.force_login(self.player)
        start = {'action': 'start', 'session_id': str(uuid4()), 'event_id': 'e1', 'seq': 1}
        with override_settings(ABYSS_PUBLIC=True):
            html = page.get('/abyss/cryptic/b-1/').content.decode()
            self.assertIn('data-timing-url="/abyss/cryptic/b-1/timing/"', html)
            for url in ('/abyss/cryptic/b-1/timing/', '/cryptic/{}/timing/'.format(offer.share_hash)):
                reply = page.post(url, data=json.dumps(start), content_type='application/json')
                self.assertEqual(reply.status_code, 200, (url, reply.content[:300]))

    def test_a_withdrawn_draft_is_edited_and_the_same_task_updated(self):
        from games.models import CrypticOffer

        offer = self._offer()
        request_publication('cryptic', offer, self.author)
        offer.refresh_from_db()
        task_group_id = offer.task_group_id
        withdraw('cryptic', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.status, CrypticOffer.STATUS_DRAFT)
        # Снятый снова открывается лёгкой страницей черновика.
        self.assertTemplateUsed(self.client.get(offer.play_url()), 'site/cryptic_offer_play.html')

        CrypticOffer.objects.filter(pk=offer.pk).update(
            clue='Разбитый полк — кровопийца в кровати', markup='*Разбитый* (полк) — | {кровопийца в кровати}',
        )
        offer.refresh_from_db()
        request_publication('cryptic', offer, self.author)
        offer.refresh_from_db()
        self.assertEqual(offer.task_group_id, task_group_id)
        self.assertEqual(Task.objects.filter(task_group_id=task_group_id).count(), 1)
        self.assertEqual(
            Task.objects.get(task_group_id=task_group_id).tags['cryptic_clue'], 'Разбитый полк — кровопийца в кровати',
        )

    def test_in_the_abyss_the_draft_check_is_closed_and_the_author_goes_back_to_his_list(self):
        from django.urls import reverse

        offer = self._offer()
        request_publication('cryptic', offer, self.author)
        check = reverse('ui_cryptic_offer_check', args=[offer.share_hash])
        self.assertEqual(Client().post(check, {'text': '', 'give_up': '1'}).status_code, 404)
        self.client.force_login(self.author)
        page = self.client.get(offer.play_url())
        self.assertEqual(page.context['back_url'], '/create_cryptic/')

    def test_a_draft_without_a_breakdown_stays_out(self):
        from games.models import TaskGroup

        before = TaskGroup.objects.count()
        # A breakdown in words is enough for the editors, not for the Abyss: hints need the formula.
        with self.assertRaisesMessage(AbyssError, 'подробным разбором'):
            request_publication('cryptic', self._offer(markup='', formula='', comment='анаграмма'), self.author)
        self.assertEqual(TaskGroup.objects.count(), before)

    def test_sent_with_consent_moderator_publishes(self):
        from games.models import CrypticOffer

        offer = self._offer()
        CrypticOffer.objects.filter(pk=offer.pk).update(status=CrypticOffer.STATUS_SENT)
        offer.refresh_from_db()
        set_fallback('cryptic', offer, True)
        entry = publish_offer('cryptic', offer)
        self.assertEqual(entry.status, AbyssEntry.STATUS_PUBLISHED)
        offer.refresh_from_db()
        self.assertTrue(Task.objects.filter(task_group_id=offer.task_group_id).exists())
        self.assertEqual(offer_keyboard('cryptic', offer.pk)['inline_keyboard'][1][0]['callback_data'],
                         'offer:cryptic.abyss:{}'.format(offer.pk))

    @override_settings(ABYSS_PUBLIC=True)
    def test_author_page_sends_with_consent(self):
        offer = self._offer()
        self.client.force_login(self.author)
        self.assertContains(self.client.get('/create_cryptic/'), 'id="offer-edit-abyss"')
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            response = self.client.post(
                '/create_cryptic/{}/send/'.format(offer.pk), data=json.dumps({'abyss_fallback': True}),
                content_type='application/json',
            )
        self.assertEqual(response.json()['offer']['abyss']['status'], AbyssEntry.STATUS_FALLBACK)
        offer.refresh_from_db()
        self.assertTrue(Task.objects.filter(task_group_id=offer.task_group_id).exists())


class DepthTests(AbyssTestBase):
    """«Глубина»: старые задания в каталоге только для клуба, ссылка работает всегда."""

    def _old_and_new(self):
        from datetime import timedelta

        from django.utils import timezone

        old = self._published(title='Старая')
        AbyssEntry.objects.filter(kind='ladder', offer_id=old.pk).update(
            published_at=timezone.now() - timedelta(days=40),
        )
        new = self._published(title='Свежая')
        return old, new

    def test_free_at_launch(self):
        self._old_and_new()
        data = catalog(user=self.player)
        self.assertEqual(data['deep_count'], 0)
        self.assertFalse(any(row.is_deep for row in data['rows']))

    @override_settings(ABYSS_FREE_DAYS=30, ABYSS_PUBLIC=True)
    def test_old_ones_sink_below_the_line_for_non_members(self):
        old, new = self._old_and_new()
        data = catalog(sort=SORT_BEST, user=self.player)
        self.assertEqual([row.title for row in data['rows']], ['Свежая', 'Старая'])
        self.assertEqual([row.is_deep for row in data['rows']], [False, True])
        self.assertEqual([row.title for row in hub_teaser(user=self.player)], ['Свежая'])

        client = Client()
        client.force_login(self.player)
        page = client.get('/abyss/')
        self.assertContains(page, 'Глубже — для клуба')
        self.assertContains(page, 'data-club-paywall="abyss"')
        self.assertContains(page, 'старше 30 дней')
        # Прямая ссылка работает.
        self.assertEqual(client.get('/ladder/{}/'.format(old.share_hash)).status_code, 200)

        # Автор свои видит всегда.
        self.assertFalse(any(row.is_deep for row in catalog(user=self.author)['rows']))

    @override_settings(ABYSS_FREE_DAYS=30)
    def test_members_see_everything(self):
        from django.utils import timezone

        from games.models import ClubEntitlement

        self._old_and_new()
        ClubEntitlement.objects.create(
            user=self.player, kind=ClubEntitlement.KIND_MANUAL, starts_at=timezone.now(),
        )
        data = catalog(user=self.player)
        self.assertEqual(data['deep_count'], 0)
        self.assertEqual(len(data['rows']), 2)


@override_settings(ABYSS_PUBLIC=True)
class NumberedPageTests(AbyssTestBase):
    """«Лесенка №Б-7» по адресу /abyss/ladder/b-7/: хэш автора на странице не появляется."""

    def _player(self):
        client = Client()
        client.force_login(self.player)
        return client

    def test_numbers_go_per_kind_from_one_and_stay(self):
        first = self._published(title='Первая')
        second = self._published(title='Вторая')
        self.assertEqual((self._entry(first).number, self._entry(second).number), (1, 2))
        withdraw('ladder', first, self.author)
        first.refresh_from_db()
        moderate(request_publication('ladder', first, self.author).pk, approve=True)
        self.assertEqual(self._entry(first).number, 1)
        self.assertEqual(self._entry(first).path, '/abyss/ladder/b-1/')
        row = next(row for row in catalog(user=self.player)['rows'] if row.offer_id == first.pk)
        self.assertEqual(row.play_url, '/abyss/ladder/b-1/')

    def test_the_numbered_page_never_shows_the_hash(self):
        offer = self._published()
        task = Task.objects.get(task_group_id=offer.task_group_id)
        client = self._player()
        page = client.get('/abyss/ladder/b-1/')
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn('Лесенка №Б-1', html)
        self.assertIn('data-abyss-plaque', html)
        self.assertNotIn(offer.share_hash, html)
        self.assertIn('data-timing-url="/abyss/ladder/b-1/timing/"', html)
        # Единственное неизвестное слово: после него Лесенка решена и приходит карточка результата.
        answer = client.post(
            '/send_attempt/{}/'.format(task.pk), {'game_id': 'ladder', 'word_index': '1', 'word': 'РОТ'},
            HTTP_X_INTEROVES_PLAY_MODE='personal',
        )
        self.assertEqual(answer.status_code, 200, answer.content[:300])
        self.assertNotIn(offer.share_hash, answer.content.decode())
        self.assertIn('/abyss/ladder/b-1/', answer.content.decode())
        timing = client.get('/abyss/ladder/b-1/timing/')
        self.assertEqual(timing.status_code, 200, timing.content)
        self.assertNotIn(offer.share_hash, timing.content.decode())
        self.assertTrue(PlayerCompletedGame.objects.filter(task_group_id=offer.task_group_id, user=self.player).exists())
        # По хэшу задание открывается, как всегда, и делится тоже номером.
        by_hash = client.get('/ladder/{}/'.format(offer.share_hash)).content.decode()
        self.assertIn('/abyss/ladder/b-1/', by_hash)

    def test_gone_and_unknown(self):
        offer = self._published()
        withdraw('ladder', offer, self.author)
        self.assertEqual(self._player().get('/abyss/ladder/b-1/').status_code, 410)
        self.assertEqual(self._player().get('/abyss/ladder/b-9/').status_code, 404)
        self.assertEqual(self._player().get('/abyss/ladder/7/').status_code, 404)
        self.assertEqual(self._player().get('/abyss/nope/b-1/').status_code, 404)

    @override_settings(ABYSS_FREE_DAYS=30)
    def test_the_depth_locks_old_numbers_not_the_hash(self):
        from datetime import timedelta

        from django.utils import timezone

        offer = self._published()
        AbyssEntry.objects.filter(pk=self._entry(offer).pk).update(published_at=timezone.now() - timedelta(days=40))
        locked = self._player().get('/abyss/ladder/b-1/')
        self.assertContains(locked, 'data-club-paywall="abyss"')
        self.assertNotContains(locked, offer.share_hash)
        self.assertEqual(self._player().get('/ladder/{}/'.format(offer.share_hash)).status_code, 200)
        author = Client()
        author.force_login(self.author)
        self.assertNotContains(author.get('/abyss/ladder/b-1/'), 'data-club-paywall="abyss"')

    def test_salad_and_cryptic_by_number_have_no_hash_either(self):
        import re

        from games.club.offers.salad import (
            create_offer as create_salad,
            send_offer as send_salad,
            update_offer_content as update_salad,
        )
        from games.console.games.salad import ensure_word_salad_game
        from games.models import WordSaladOffer
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_offer_salad import VALID_GRID, _ensure_reference_rows

        _ensure_reference_rows()
        ensure_word_salad_game()
        salad = create_salad(self.author, kind=WordSaladOffer.KIND_FULL)
        update_salad(salad, theme='Буквы', grid_text=VALID_GRID, words_text='BCDE\nFGHI\nJKLM\nNOPQ')
        salad = send_salad(WordSaladOffer.objects.get(pk=salad.pk))
        set_fallback('salad', salad, True)
        publish_offer('salad', salad)

        client = self._player()
        html = client.get('/abyss/salad/b-1/').content.decode()
        self.assertIn('Салатик №Б-1', html)
        self.assertNotIn(salad.share_hash, html)
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(r'name="gameplay_context" value="([^"]+)"', html).group(1)
        for path in ([0, 1, 2, 3], [7, 6, 5, 4], [8, 9, 10, 11], [15, 14, 13, 12]):
            answer = client.post('/send_attempt/{}/'.format(task_id), {
                'gameplay_context': context, 'variable': task_id, 'game_id': 'salad', 'action': 'solve',
                'path': json.dumps(path), 'correct_only': '1',
            }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertEqual(answer.status_code, 200, answer.content[:200])
            self.assertNotIn(salad.share_hash, answer.content.decode())
        self.assertIn('/abyss/salad/b-1', answer.content.decode())

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        cryptic = CrypticTests._offer(self)
        moderate(request_publication('cryptic', cryptic, self.author).pk, approve=True)
        cryptic.refresh_from_db()
        html = client.get('/abyss/cryptic/b-1/').content.decode()
        self.assertIn('Криптик №Б-1', html)
        self.assertNotIn(cryptic.share_hash, html)
        task = Task.objects.get(task_group_id=cryptic.task_group_id)
        answer = client.post('/send_attempt/{}/'.format(task.pk), {'text': 'клоп', 'game_id': 'cryptic'})
        self.assertNotIn(cryptic.share_hash, answer.content.decode())


@override_settings(ABYSS_PUBLIC=True)
class NumberedGameTests(AbyssTestBase):
    """Алфавитка и Цензурка по номеру: страница и все её запросы без хэша."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        _ensure_alphabetty_game()

    def _player(self):
        client = Client()
        client.force_login(self.player)
        return client

    def _alphabetty(self):
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.models import AlphabettyOffer

        offer = create_ab(self.author)
        update_ab(offer, word='БЛЯМБУРГЕТОНИК')
        moderate(request_publication('alphabetty', offer, self.author).pk, approve=True)
        return AlphabettyOffer.objects.get(pk=offer.pk)

    def test_alphabetty_by_number(self):
        offer = self._alphabetty()
        self.assertEqual(catalog(user=self.player)['rows'][0].play_url, '/abyss/alphabetty/b-1/')
        client = self._player()
        html = client.get('/abyss/alphabetty/b-1/').content.decode()
        self.assertIn('Алфавитка №Б-1', html)
        self.assertIn('data-guess-url="/abyss/alphabetty/b-1/guess/"', html)
        self.assertIn('data-abyss-plaque', html)
        self.assertNotIn(offer.share_hash, html)
        for word in ('год', 'БЛЯМБУРГЕТОНИК'):
            answer = client.post(
                '/abyss/alphabetty/b-1/guess/', data=json.dumps({'word': word}), content_type='application/json',
            )
            self.assertEqual(answer.status_code, 200, answer.content[:200])
            self.assertNotIn(offer.share_hash, answer.content.decode())
        won = answer.json()
        self.assertTrue(won['won'])
        self.assertEqual(won['share_lines'][0], '🔤 Алфавитка №Б-1')
        self.assertTrue(won['share_lines'][-1].endswith('/abyss/alphabetty/b-1'))
        self.assertEqual(won['share_card']['title'], 'Алфавитка №Б-1')
        state = client.get('/abyss/alphabetty/b-1/state/')
        self.assertEqual(state.status_code, 200)
        self.assertNotIn(offer.share_hash, state.content.decode())
        self.assertEqual(client.get('/abyss/alphabetty/b-1/nope/').status_code, 404)
        # По хэшу автора запросы идут по хэшу, а делится страница номером.
        by_hash = client.get('/alphabetty/{}/'.format(offer.share_hash)).content.decode()
        self.assertIn('data-guess-url="/alphabetty/{}/guess/"'.format(offer.share_hash), by_hash)
        self.assertIn('Алфавитка №Б-1', by_hash)

    @override_settings(ABYSS_FREE_DAYS=30)
    def test_the_depth_closes_numbered_requests_too(self):
        from datetime import timedelta

        from django.utils import timezone

        offer = self._alphabetty()
        AbyssEntry.objects.filter(kind='alphabetty', offer_id=offer.pk).update(
            published_at=timezone.now() - timedelta(days=40),
        )
        client = self._player()
        self.assertEqual(client.get('/abyss/alphabetty/b-1/state/').status_code, 404)
        self.assertEqual(client.get('/alphabetty/{}/state/'.format(offer.share_hash)).status_code, 200)

    def test_censorly_by_number(self):
        from html import unescape

        from games.club.offers.censorly import create_offer as create_cz
        from games.models import RandomCensorlyGame
        from games.tests.test_censorly import _make_puzzle_task

        _game, _task, party_hash, _puzzle = _make_puzzle_task(title='Москва')
        _game.__class__.objects.filter(id='censorly').update(is_ready=True)
        offer = create_cz(self.author, RandomCensorlyGame.objects.get(share_hash=party_hash))
        moderate(request_publication('censorly', offer, self.author).pk, approve=True)
        self.assertEqual(catalog(user=self.player)['rows'][0].play_url, '/abyss/censorly/b-1/')

        client = self._player()
        html = client.get('/abyss/censorly/b-1/').content.decode()
        self.assertIn('Цензурка №Б-1', html)
        self.assertIn('data-abyss-plaque', html)
        self.assertNotIn(party_hash, html)
        token = unescape(re.search(r'id="censorly-root"[^>]*data-context-token="([^"]+)"', html).group(1))
        won = client.post(
            '/abyss/censorly/b-1/guess/', data=json.dumps({'word': 'Москва'}), content_type='application/json',
            HTTP_X_INTEROVES_GAMEPLAY_CONTEXT=token,
        )
        self.assertEqual(won.status_code, 200, won.content[:200])
        self.assertEqual(won.json()['status'], 'won')
        # Метрика получает id партии (её номер в расписании — хэш), игроку он не показывается.
        shown = {key: value for key, value in won.json().items() if key != 'analytics_events'}
        self.assertNotIn(party_hash, json.dumps(shown, ensure_ascii=False))
        self.assertIn('/abyss/censorly/b-1', won.content.decode())
        for path in ('state/', 'statistics/'):
            reply = client.get('/abyss/censorly/b-1/' + path)
            self.assertEqual(reply.status_code, 200, (path, reply.content[:200]))
            self.assertNotIn(party_hash, reply.content.decode())
        solved = client.get('/abyss/censorly/b-1/').content.decode()
        self.assertNotIn(party_hash, solved)
        self.assertIn('data-statistics-url="/abyss/censorly/b-1/statistics/"', solved)


@override_settings(ABYSS_PUBLIC=True)
class CatalogPageTests(AbyssTestBase):
    """Страница каталога: шапка как у разделов, «мало заданий», ответы решённых."""

    def _page(self, query=''):
        client = Client()
        client.force_login(self.player)
        return client.get('/abyss/' + query).content.decode()

    def test_few_entries_hide_the_order_and_the_create_link_on_top(self):
        from games.abyss import catalog as catalog_module

        first = self._published(title='Первая')
        self._published(title='Вторая')
        self._complete(first, self.staff)
        self._like(first, self.staff)
        page = self._page()
        self.assertNotIn('new-segmented', page)
        self.assertNotIn('href="#abyss-create"', page)
        # Новые сверху, хотя у первой лайк.
        self.assertLess(page.index('Вторая'), page.index('Первая'))
        self.assertIn('data-hide-solved-toggle', page)
        self.assertIn('class="new-rules-trigger"', page)
        self.assertNotIn('Что это?', page)
        with patch.object(catalog_module, 'FEW_ROWS', 2):
            page = self._page()
            self.assertIn('new-segmented', page)
            self.assertIn('href="#abyss-create"', page)
            self.assertLess(page.index('Первая'), page.index('Вторая'))
            self.assertIn('href="?sort=new"', page)

    def test_create_links_go_in_the_main_page_order(self):
        page = self._page()
        labels = re.findall(r'<i class="ph ph-[a-z-]+" aria-hidden="true"></i> (Лесенку|Салатик|Цензурку|Криптик|Алфавитку)</a>', page)
        self.assertEqual(labels, ['Лесенку', 'Салатик', 'Цензурку', 'Криптик', 'Алфавитку'])

    def test_solved_rows_show_answers_with_a_toggle(self):
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        game = _ensure_alphabetty_game()
        word = create_ab(self.author)
        update_ab(word, word='БЛЯМБУРГЕТОНИК')
        moderate(request_publication('alphabetty', word, self.author).pk, approve=True)
        ladder = self._published()
        self._complete(ladder, self.player)
        page = self._page()
        self.assertNotIn('БЛЯМБУРГЕТОНИК', page)
        self.assertNotIn('data-hide-answers-toggle', page)
        self.assertEqual(page.count('data-fully-solved="1"'), 1)

        word.refresh_from_db()
        PlayerCompletedGame.objects.create(
            user=self.player, game=game, task_group=word.task_group, game_kind='alphabetty',
            game_instance_id=game_instance_id_for_task_group(game, word.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )
        page = self._page()
        self.assertIn('<span class="new-task__answer">БЛЯМБУРГЕТОНИК</span>', page)
        self.assertIn('data-hide-answers-toggle', page)

    def test_kind_filter_lists_every_kind_in_the_main_page_order(self):
        self._published()
        page = self._page()
        chips = re.findall(r'</i>(Лесенки|Салатики|Цензурки|Криптики|Алфавитки) <span class="abyss-chip__count">(\d+)</span>', page)
        self.assertEqual(chips, [('Лесенки', '1'), ('Салатики', '0'), ('Цензурки', '0'), ('Криптики', '0'), ('Алфавитки', '0')])
        self.assertIn('Все <span class="abyss-chip__count">1</span>', page)
        salads = self._page('?kind=salad')
        self.assertNotIn('Столицы наоборот', salads)
        self.assertIn('Таких заданий в Бездне пока нет. <a class="new-link-dotted" href="/create_salad/">Придумать Салатик</a>', salads)
        self.assertIn('Столицы наоборот', self._page('?kind=ladder'))


@override_settings(ABYSS_PUBLIC=True)
class LiveEditTests(AbyssTestBase):
    """Автор правит задание, которое уже в Бездне, как админ в консоли."""

    def setUp(self):
        self.client.force_login(self.author)

    def _post(self, url, body):
        return self.client.post(url, data=json.dumps(body), content_type='application/json')

    def _ladder_body(self, **overrides):
        body = {
            'words': ['КОТ', 'РОТ', 'РОД'], 'hints': ['подсказка', 'подсказка'],
            'intro': 'Описание перед лесенкой', 'title': 'Столицы наоборот',
            'author': 'Анна Автор', 'comment': '', 'mixed_script': False,
        }
        return {**body, **overrides}

    def _jobs(self, task):
        from games.models import WordSaladRecheckJob

        return WordSaladRecheckJob.objects.filter(task=task)

    def _someone_played(self, offer):
        """Игрок, не автор, ответил: с этого момента ответ (и сетка Салатика) закреплён."""
        from games.models import Attempt

        task = Task.objects.filter(task_group_id=offer.task_group_id).order_by('pk').first()
        Attempt.manager.create(task=task, user=self.player, text='x', status='Wrong')

    def test_ladder_in_the_abyss_is_edited_and_players_are_rechecked(self):
        offer = self._published()
        task = Task.objects.get(task_group=offer.task_group, number='1')
        page = self.client.get('/create_ladder/')
        row = {r['id']: r for r in page.context['offers_json']}[offer.pk]
        self.assertFalse(row['can_edit'])
        self.assertTrue(row['abyss']['editable'])

        with patch('games.club.offers.ladder.reset_all_raddle_progress') as reset_all:
            hints_only = self._post(
                '/create_ladder/{}/'.format(offer.pk),
                self._ladder_body(hints=['новая подсказка', 'подсказка'], title='Новое название'),
            )
            self.assertEqual(hints_only.status_code, 200, hints_only.content)
            # Подсказки ответов не меняют: перепроверять нечего, прогресс не стирается.
            self.assertFalse(self._jobs(task).exists())
            response = self._post(
                '/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ', 'РОТ', 'РОГ']),
            )
        self.assertEqual(response.status_code, 200, response.content)
        reset_all.assert_not_called()
        self.assertEqual(response.json()['offer']['abyss']['status'], 'published')
        task.refresh_from_db()
        self.assertEqual(task.answer, 'КОТ\nРОТ\nРОГ')
        job = self._jobs(task).get(status='pending')
        self.assertEqual((job.game_id, job.task_revision), ('ladder', task.attempt_revision))
        self.assertEqual(LadderOffer.objects.get(pk=offer.pk).status, 'abyss')

    def test_title_edit_reaches_the_catalog(self):
        offer = self._published()
        self.assertEqual(catalog()['rows'][0].title, 'Столицы наоборот')
        self._post('/create_ladder/{}/'.format(offer.pk), self._ladder_body(title='Новое название'))
        self.assertEqual(catalog()['rows'][0].title, 'Новое название')

    def test_an_invalid_ladder_is_refused_and_the_old_one_stays(self):
        offer = self._published()
        response = self._post('/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ']))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.get(task_group=offer.task_group, number='1').answer, 'КОТ\nРОТ\nРОД')

    def test_sent_and_hidden_offers_are_not_live(self):
        sent = self._sent(title='Отправлена')
        response = self._post('/create_ladder/{}/'.format(sent.pk), self._ladder_body())
        self.assertEqual(response.status_code, 400)
        self.assertIn('нельзя', response.json()['error'])
        # Чужое задание в Бездне не правится.
        offer = self._published()
        other = Client()
        other.force_login(self.player)
        self.assertEqual(other.post(
            '/create_ladder/{}/'.format(offer.pk), data=json.dumps(self._ladder_body()),
            content_type='application/json',
        ).status_code, 404)

    def _published_salad(self, *, drained=True):
        """``drained`` — воркер уже прошёл перепроверку, которую ставит публикация."""
        from games.club.offers.salad import create_offer as create_salad, update_offer_content as update_salad
        from games.console.games.salad import ensure_word_salad_game
        from games.models import WordSaladOffer
        from games.tests.test_offer_salad import VALID_GRID

        ensure_word_salad_game()
        salad = create_salad(self.author, kind=WordSaladOffer.KIND_FULL)
        update_salad(salad, theme='Буквы', grid_text=VALID_GRID, words_text='BCDE\nFGHI\nJKLM\nNOPQ')
        salad = WordSaladOffer.objects.get(pk=salad.pk)
        request_publication('salad', salad, self.author)
        entry = AbyssEntry.objects.get(kind='salad', offer_id=salad.pk)
        moderate(entry.pk, approve=True)
        salad = WordSaladOffer.objects.get(pk=salad.pk)
        if drained:
            self._jobs(Task.objects.get(task_group=salad.task_group, number='1')).delete()
        return salad

    def _salad_body(self, **overrides):
        from games.tests.test_offer_salad import VALID_GRID

        body = {
            'theme': 'Буквы', 'grid_text': VALID_GRID, 'words_text': 'BCDE\nFGHI\nJKLM\nNOPQ',
            'rare_words_text': '', 'near_words_text': '', 'comment': '',
        }
        return {**body, **overrides}

    def test_salad_answers_and_rare_finds_recheck_everyone(self):
        from games.models import WordSaladRecheckItem

        salad = self._published_salad()
        task = Task.objects.get(task_group=salad.task_group, number='1')
        url = '/create_salad/{}/'.format(salad.pk)

        theme_only = self._post(url, self._salad_body(theme='Новые буквы'))
        self.assertEqual(theme_only.status_code, 200, theme_only.content)
        self.assertFalse(self._jobs(task).exists())
        task.refresh_from_db()
        self.assertEqual(task.theme, 'Новые буквы')

        response = self._post(url, self._salad_body(theme='Новые буквы', rare_words_text='CDE'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['offer']['abyss']['editable'])
        task.refresh_from_db()
        job = self._jobs(task).get(status='pending')
        self.assertEqual((job.game_id, job.task_revision), ('salad', task.attempt_revision))
        # Словарь находок тоже обновится.
        self.assertTrue(WordSaladRecheckItem.objects.filter(job=job, actor_key='__dictionary_scan__').exists())

    def test_an_unfinished_salad_does_not_replace_the_live_one(self):
        salad = self._published_salad()
        task = Task.objects.get(task_group=salad.task_group, number='1')
        before = task.checker_data
        response = self._post('/create_salad/{}/'.format(salad.pk), self._salad_body(grid_text='A B'))
        self.assertEqual(response.status_code, 400)
        task.refresh_from_db()
        self.assertEqual(task.checker_data, before)
        response = self._post('/create_salad/{}/'.format(salad.pk), self._salad_body(theme=''))
        self.assertEqual(response.status_code, 400)
        self.assertIn('тему', response.json()['error'])

    def test_the_grid_of_a_salad_that_came_out_stays(self):
        salad = self._published_salad()
        task = Task.objects.get(task_group=salad.task_group, number='1')
        before = task.checker_data
        # Автор сам решал своё задание: это ещё не игроки.
        from games.models import Attempt
        Attempt.manager.create(task=task, user=self.author, text='x', status='Wrong')
        page = self.client.get('/create_salad/')
        self.assertFalse({r['id']: r for r in page.context['offers_json']}[salad.pk]['abyss']['played'])
        self._someone_played(salad)
        page = self.client.get('/create_salad/')
        self.assertTrue({r['id']: r for r in page.context['offers_json']}[salad.pk]['abyss']['played'])
        response = self._post('/create_salad/{}/'.format(salad.pk), self._salad_body(
            grid_text='A C D E\nI H G F\nJ K L M\nQ P O N', words_text='ACDE\nFGHI\nJKLM\nNOPQ',
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn('её не поменять', response.json()['error'])
        task.refresh_from_db()
        self.assertEqual(task.checker_data, before)
        # Списки слов при той же сетке править можно.
        self.assertEqual(self._post(
            '/create_salad/{}/'.format(salad.pk), self._salad_body(rare_words_text='CDE'),
        ).status_code, 200)

    def test_the_grid_can_change_while_the_salad_waits_for_review(self):
        from games.club.offers.salad import create_offer as create_salad, update_offer_content as update_salad
        from games.console.games.salad import ensure_word_salad_game
        from games.models import WordSaladOffer
        from games.tests.test_offer_salad import VALID_GRID

        ensure_word_salad_game()
        salad = create_salad(self.author, kind=WordSaladOffer.KIND_FULL)
        update_salad(salad, theme='Буквы', grid_text=VALID_GRID, words_text='BCDE\nFGHI\nJKLM\nNOPQ')
        request_publication('salad', WordSaladOffer.objects.get(pk=salad.pk), self.author)
        self.assertEqual(AbyssEntry.objects.get(kind='salad', offer_id=salad.pk).status, AbyssEntry.STATUS_PENDING)
        response = self._post('/create_salad/{}/'.format(salad.pk), self._salad_body(
            grid_text='A C D E\nI H G F\nJ K L M\nQ P O N', words_text='ACDE\nFGHI\nJKLM\nNOPQ',
        ))
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_withdrawn_salad_keeps_its_players(self):
        """Снятый Салатик — черновик, но его решали: сетка та же, игроков перепроверяют."""
        salad = self._published_salad()
        task = Task.objects.get(task_group=salad.task_group, number='1')
        self._someone_played(salad)
        withdraw('salad', salad, self.author)
        salad.refresh_from_db()
        self.assertEqual(salad.status, 'draft')
        url = '/create_salad/{}/'.format(salad.pk)
        before = task.checker_data

        moved = self._post(url, self._salad_body(
            grid_text='A C D E\nI H G F\nJ K L M\nQ P O N', words_text='ACDE\nFGHI\nJKLM\nNOPQ',
        ))
        self.assertEqual(moved.status_code, 400)
        self.assertIn('её не поменять', moved.json()['error'])
        # Недописанный черновик сохраняется в предложении, игроки решают прежний Салатик.
        unfinished = self._post(url, self._salad_body(words_text='BCDE\nFGHI\nJKLM\nNO'))
        self.assertEqual(unfinished.status_code, 200, unfinished.content)
        task.refresh_from_db()
        self.assertEqual(task.checker_data, before)
        self.assertFalse(self._jobs(task).exists())

        self.assertEqual(self._post(url, self._salad_body(rare_words_text='CDE')).status_code, 200)
        task.refresh_from_db()
        self.assertEqual(self._jobs(task).get(status='pending').task_revision, task.attempt_revision)

    def test_publishing_a_salad_rechecks_its_players(self):
        """В Бездне у Салатика нет места в расписании, а игроков после снятия и правок перепроверить нужно."""
        salad = self._published_salad(drained=False)
        task = Task.objects.get(task_group=salad.task_group, number='1')
        self.assertTrue(self._jobs(task).filter(game_id='salad').exists())

    def test_a_withdrawn_ladder_is_rechecked_not_reset(self):
        offer = self._published()
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self._someone_played(offer)
        withdraw('ladder', offer, self.author)
        with patch('games.club.offers.ladder.reset_all_raddle_progress') as reset_all:
            response = self._post(
                '/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ', 'РОТ', 'РОГ']),
            )
        self.assertEqual(response.status_code, 200, response.content)
        reset_all.assert_not_called()
        task.refresh_from_db()
        self.assertEqual(self._jobs(task).get(status='pending').task_revision, task.attempt_revision)

    def test_a_theme_edit_restarts_a_recheck_it_would_cut_short(self):
        """Правка темы меняет attempt_revision: идущая перепроверка без этого бросилась бы."""
        salad = self._published_salad()
        task = Task.objects.get(task_group=salad.task_group, number='1')
        url = '/create_salad/{}/'.format(salad.pk)
        self._post(url, self._salad_body(rare_words_text='CDE'))
        first = self._jobs(task).get()
        self._post(url, self._salad_body(rare_words_text='CDE', theme='Другая'))
        task.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(first.status, 'superseded')
        self.assertEqual(self._jobs(task).get(status='pending').task_revision, task.attempt_revision)

    def test_cryptic_in_the_abyss_is_edited_with_the_full_check(self):
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        offer = CrypticOffer.objects.create(user=self.author, share_hash=allocate_share_hash(), **values)
        moderate(request_publication('cryptic', offer, self.author).pk, approve=True)
        url = '/create_cryptic/{}/'.format(offer.pk)

        refused = self._post(url, {**values, 'markup': ''})
        self.assertEqual(refused.status_code, 400)
        self.assertIn('разбор', refused.json()['error'])
        self.assertEqual(CrypticOffer.objects.get(pk=offer.pk).markup, FIELDS['markup'])

        response = self._post(url, {**values, 'comment': 'поправила'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['offer']['status'], 'abyss')
        self.assertEqual(CrypticOffer.objects.get(pk=offer.pk).comment, 'поправила')

    def test_the_answer_of_a_cryptic_that_came_out_stays(self):
        """Ответ не меняется ни в Бездне, ни после снятия; пробелы и всё остальное — можно."""
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        values['answer'] = values['answer'].upper()
        offer = CrypticOffer.objects.create(user=self.author, share_hash=allocate_share_hash(), **values)
        moderate(request_publication('cryptic', offer, self.author).pk, approve=True)
        url = '/create_cryptic/{}/'.format(offer.pk)
        self._someone_played(CrypticOffer.objects.get(pk=offer.pk))
        page = self.client.get('/create_cryptic/')
        self.assertTrue({r['id']: r for r in page.context['offers_json']}[offer.pk]['abyss']['played'])

        refused = self._post(url, {**values, 'answer': 'КЛОПЫ'})
        self.assertEqual(refused.status_code, 400)
        self.assertIn('ответ не поменять', refused.json()['error'])
        self.assertEqual(CrypticOffer.objects.get(pk=offer.pk).answer, 'КЛОП')
        self.assertEqual(self._post(url, {**values, 'answer': 'к-лоп', 'comment': 'x'}).status_code, 200)

        withdraw('cryptic', CrypticOffer.objects.get(pk=offer.pk), self.author)
        self.assertEqual(CrypticOffer.objects.get(pk=offer.pk).status, 'draft')
        refused = self._post(url, {**values, 'answer': 'КЛОПЫ'})
        self.assertEqual(refused.status_code, 400)

    def test_the_answer_can_change_while_the_cryptic_waits_for_review(self):
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        offer = CrypticOffer.objects.create(user=self.author, share_hash=allocate_share_hash(), **values)
        self.assertEqual(request_publication('cryptic', offer, self.author).status, AbyssEntry.STATUS_PENDING)
        # Подсказка и разбор под другой ответ: никто, кроме модератора, его ещё не решал.
        response = self._post('/create_cryptic/{}/'.format(offer.pk), {
            **values, 'clue': 'Разбитый лоп — кровопийца в постели',
            'markup': '*Разбитый* (лоп) — | {кровопийца в постели}', 'formula': 'анаг[Разбитый](ЛОП)',
            'answer': 'пол',
        })
        self.assertEqual(response.status_code, 200, response.content.decode())
        self.assertEqual(CrypticOffer.objects.get(pk=offer.pk).answer, 'ПОЛ')

    def test_alphabetty_in_the_abyss_is_not_edited(self):
        from games.abyss.editing import live_edit_allowed
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.models import AlphabettyOffer
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        _ensure_alphabetty_game()
        offer = create_ab(self.author)
        update_ab(offer, word='БЛЯМБУРГЕТОНИК')
        offer = AlphabettyOffer.objects.get(pk=offer.pk)
        request_publication('alphabetty', offer, self.author)
        offer.refresh_from_db()
        self.assertFalse(live_edit_allowed('alphabetty', offer))
        response = self._post('/create_alphabetty/{}/'.format(offer.pk), {'word': 'КОТОФЕЙ'})
        self.assertEqual(response.status_code, 400)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_editing_a_puzzle_under_review_sends_the_moderator_a_fresh_card(self, send_admin):
        offer = self._draft()
        request_publication('ladder', offer, self.author)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_PENDING)
        with self.captureOnCommitCallbacks(execute=True):
            response = self._post(
                '/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ', 'РОТ', 'РОГ']),
            )
        self.assertEqual(response.status_code, 200, response.content)
        text = send_admin.call_args.args[0]
        self.assertIn('Автор поправил', text)
        self.assertIn('РОГ', text)
        # Одобренное автор тоже не меняет незаметно: в чат уходит, каким оно стало.
        send_admin.reset_mock()
        moderate(self._entry(offer).pk, approve=True)
        with self.captureOnCommitCallbacks(execute=True):
            self._post('/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ', 'РОТ', 'РОД']))
        text = send_admin.call_args.args[0]
        self.assertIn('Автор поправил: Лесенка №Б-1 в Бездне', text)
        self.assertIn('РОД', text)
        self.assertIn('hide', json.dumps(send_admin.call_args.kwargs['reply_markup']))

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_editing_an_invitation_is_reported_without_buttons(self, send_admin):
        offer = self._sent()
        publish_offer('ladder', offer)
        self.assertEqual(self._entry(offer).status, AbyssEntry.STATUS_INVITED)
        with self.captureOnCommitCallbacks(execute=True):
            response = self._post(
                '/create_ladder/{}/'.format(offer.pk), self._ladder_body(words=['КОТ', 'РОТ', 'РОГ']),
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('в приглашении в Бездну', send_admin.call_args.args[0])
        # Приглашение решает автор: модератору тут скрывать нечего.
        self.assertIsNone(send_admin.call_args.kwargs['reply_markup'])

    def test_saving_without_changes_keeps_the_task_revision(self):
        """Ревизия ключует офлайн-пакеты игроков и отсекает перепроверку: без правок её не трогаем."""
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        ladder = self._published()
        ladder_task = Task.objects.get(task_group=ladder.task_group, number='1')
        salad = self._published_salad()
        salad_task = Task.objects.get(task_group=salad.task_group, number='1')
        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        # The page stores the answer in capitals, as players see it after solving.
        values['answer'] = values['answer'].upper()
        cryptic = CrypticOffer.objects.create(user=self.author, share_hash=allocate_share_hash(), **values)
        # Две вышли: автор проверенный, криптик выходит сразу.
        self.assertEqual(request_publication('cryptic', cryptic, self.author).status, AbyssEntry.STATUS_PUBLISHED)
        cryptic_task = Task.objects.get(task_group=CrypticOffer.objects.get(pk=cryptic.pk).task_group_id)
        revisions = [t.attempt_revision for t in (ladder_task, salad_task, cryptic_task)]

        self.assertEqual(self._post('/create_ladder/{}/'.format(ladder.pk), self._ladder_body()).status_code, 200)
        self.assertEqual(self._post(
            '/create_salad/{}/'.format(salad.pk), {**self._salad_body(), 'words_unordered': False},
        ).status_code, 200)
        # Комментарий редакторам игрокам не виден: задание не пересобирается.
        self.assertEqual(self._post(
            '/create_cryptic/{}/'.format(cryptic.pk), {**values, 'comment': 'новый'},
        ).status_code, 200)
        for task, revision in zip((ladder_task, salad_task, cryptic_task), revisions):
            task.refresh_from_db()
            self.assertEqual(task.attempt_revision, revision, task.task_type)

    def test_censorly_in_the_abyss_is_not_edited(self):
        from games.abyss.editing import live_edit_allowed
        from games.club.offers.censorly import create_offer as create_cz
        from games.models import CensorlyOffer, RandomCensorlyGame
        from games.tests.test_censorly import _make_puzzle_task

        _game, _task, share_hash, _puzzle = _make_puzzle_task(title='Москва')
        offer = create_cz(self.author, RandomCensorlyGame.objects.get(share_hash=share_hash))
        moderate(request_publication('censorly', offer, self.author).pk, approve=True)
        offer = CensorlyOffer.objects.get(pk=offer.pk)
        self.assertEqual(offer.status, CensorlyOffer.STATUS_ABYSS)
        self.assertFalse(live_edit_allowed('censorly', offer))
        page = self.client.get('/create_censorly/')
        row = {r['id']: r for r in page.context['offers_json']}[offer.pk]
        self.assertFalse(row['abyss']['editable'])


@override_settings(ABYSS_PUBLIC=True)
class TimerByNumberTests(AbyssTestBase):
    """Таймер каждого вида Бездны стартует по номеру (Криптик отвечал 404, 2026-12-17)."""

    def _publish(self, kind, offer):
        entry = request_publication(kind, offer, self.author)
        # После первого выложенного задания автор доверенный: дальше без модерации.
        if entry.status == AbyssEntry.STATUS_PENDING:
            moderate(entry.pk, approve=True)

    def _publish_ladder(self):
        self._published()

    def _publish_salad(self):
        from games.club.offers.salad import create_offer as create_salad, update_offer_content as update_salad
        from games.console.games.salad import ensure_word_salad_game
        from games.models import WordSaladOffer
        from games.tests.test_offer_salad import VALID_GRID

        ensure_word_salad_game()
        salad = create_salad(self.author, kind=WordSaladOffer.KIND_FULL)
        update_salad(salad, theme='Буквы', grid_text=VALID_GRID, words_text='BCDE\nFGHI\nJKLM\nNOPQ')
        self._publish('salad', WordSaladOffer.objects.get(pk=salad.pk))

    def _publish_alphabetty(self):
        from games.club.offers.alphabetty import create_offer as create_ab, update_offer_content as update_ab
        from games.tests.test_alphabetty import _ensure_alphabetty_game

        _ensure_alphabetty_game()
        offer = create_ab(self.author)
        update_ab(offer, word='БЛЯМБУРГЕТОНИК')
        self._publish('alphabetty', offer)

    def _publish_censorly(self):
        from games.club.offers.censorly import create_offer as create_cz
        from games.models import Game, RandomCensorlyGame
        from games.tests.test_censorly import _make_puzzle_task

        _game, _task, party_hash, _puzzle = _make_puzzle_task(title='Москва')
        Game.objects.filter(id='censorly').update(is_ready=True)
        self._publish('censorly', create_cz(self.author, RandomCensorlyGame.objects.get(share_hash=party_hash)))

    def _publish_cryptic(self):
        from games.models import CrypticOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_advent import _cryptic_game
        from games.tests.test_cryptic_offers import FIELDS

        _cryptic_game(start='2020-12-04T00:00:00+03:00')
        values = {key: FIELDS[key] for key in ('clue', 'answer', 'enumeration', 'markup', 'formula')}
        self._publish('cryptic', CrypticOffer.objects.create(
            user=self.author, share_hash=allocate_share_hash(), **values,
        ))

    def _publish_poroshki(self):
        from games.models import PoroshokOffer
        from games.sections.placement_share import allocate_share_hash
        from games.tests.test_poroshki import LINES, _poroshki_game

        _poroshki_game()
        self._publish('poroshki', PoroshokOffer.objects.create(
            user=self.author, share_hash=allocate_share_hash(), lines=LINES, answer='сбежал',
        ))

    def test_every_kind_starts_its_timer_by_number(self):
        from uuid import uuid4

        from games.abyss.kinds import ABYSS_KINDS

        client = Client()
        client.force_login(self.player)
        for kind in ABYSS_KINDS:
            with self.subTest(kind=kind):
                publish = getattr(self, '_publish_' + kind, None)
                self.assertIsNotNone(publish, 'Новый вид Бездны: добавьте сюда _publish_{}'.format(kind))
                publish()
                path = AbyssEntry.objects.get(kind=kind).path
                page = client.get(path)
                self.assertEqual(page.status_code, 200)
                self.assertIn('data-timing-url="{}timing/"'.format(path), page.content.decode())
                start = {'action': 'start', 'session_id': str(uuid4()), 'event_id': kind, 'seq': 1}
                if kind == 'alphabetty':
                    # Its clock starts with the first word, whose start says so.
                    start['first_word'] = True
                reply = client.post(path + 'timing/', data=json.dumps(start), content_type='application/json')
                self.assertEqual(reply.status_code, 200, reply.content[:300])
                self.assertEqual(reply.json()['status'], 'running')


@override_settings(ABYSS_PUBLIC=True, ABYSS_CATALOG_CACHE_SECONDS=0)
class AuthorLinkTests(AbyssTestBase):
    def _profile_url(self):
        return '/u/{}/#author'.format(Profile.objects.get(user=self.author).public_id)

    def test_author_name_opens_the_authors_profile(self):
        offer = self._published()
        url = self._profile_url()
        self.assertEqual(catalog()['rows'][0].author_url + '#author', url)
        self.assertEqual(hub_teaser(user=self.player)[0].author_url + '#author', url)
        player = Client()
        player.force_login(self.player)
        self.assertContains(player.get('/abyss/'), 'class="abyss-row__author" href="{}"'.format(url))
        plaque = player.get('/ladder/{}/'.format(offer.share_hash))
        self.assertContains(plaque, '<a href="{}">Анна Автор</a>'.format(url))

    def test_hidden_profile_gets_no_link(self):
        Profile.objects.filter(user=self.author).update(page_hidden=True)
        offer = self._published()
        self.assertEqual(catalog(user=self.player)['rows'][0].author_url, '')
        page = Client().get('/abyss/').content.decode()
        self.assertNotIn('abyss-row__author', page)
        self.assertIn('Анна Автор', page)
        self.assertNotIn('/u/', Client().get('/ladder/{}/'.format(offer.share_hash)).content.decode().split('data-abyss-plaque')[1][:400])
