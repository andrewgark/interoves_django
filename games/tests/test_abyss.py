"""Бездна: как задания попадают туда и уходят, кнопки в админ-чате, каталог и видимость."""

import json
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

    def _draft(self, *, intro='Столицы наоборот', user=None):
        offer = create_offer(user or self.author)
        update_offer_content(
            offer, words=['КОТ', 'РОТ', 'РОД'], hints=['подсказка', 'подсказка'],
            intro=intro, author='Анна Автор', comment='', mixed_script=False,
        )
        return LadderOffer.objects.get(pk=offer.pk)

    def _sent(self, *, intro='Столицы наоборот', fallback=False):
        offer = send_offer(self._draft(intro=intro))
        if fallback:
            set_fallback('ladder', offer, True)
        return offer

    def _published(self, intro='Столицы наоборот'):
        """Отправлено с согласием на Бездну, модератор выложил."""
        offer = self._sent(intro=intro, fallback=True)
        publish_offer('ladder', offer)
        return LadderOffer.objects.get(pk=offer.pk)

    def _entry(self, offer):
        return AbyssEntry.objects.get(kind='ladder', offer_id=offer.pk)

    def _like(self, offer, user, value=1):
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Like.manager.set_actor_reaction(task, value, user=user)

    def _complete(self, offer, user):
        PlayerCompletedGame.objects.create(
            user=user, game=self.game, task_group=offer.task_group, game_kind='ladder',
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
            publish_offer('censorly', self._sent())

    def test_author_hears_only_once_the_abyss_is_public(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._published()
            publish_offer('ladder', self._sent(intro='Без согласия'))
        self.assertFalse(Notification.objects.filter(user=self.author).exists())

        with override_settings(ABYSS_PUBLIC=True), self.captureOnCommitCallbacks(execute=True):
            self._published(intro='Вторая')
            publish_offer('ladder', self._sent(intro='Третья'))
        kinds = sorted(Notification.objects.filter(user=self.author).values_list('kind', flat=True))
        self.assertEqual(kinds, ['offer.abyss', 'offer.abyss_invite'])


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
        self._published(intro='Первая')
        self.assertFalse(author_is_trusted(self.author))
        self._published(intro='Вторая')
        self.assertTrue(author_is_trusted(self.author))

        with self.captureOnCommitCallbacks(execute=True):
            entry = request_publication('ladder', self._draft(intro='Третья'), self.author)

        self.assertEqual(entry.status, AbyssEntry.STATUS_PUBLISHED)
        self.assertIn('вышла сразу', send_admin.call_args.args[0])
        self.assertEqual(entry_keyboard(entry)['inline_keyboard'][0][0]['text'], '✖️ Скрыть')

    def test_one_hidden_entry_takes_trust_away(self, send_admin):
        first = self._published(intro='Первая')
        self._published(intro='Вторая')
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
        for intro in ('Первая', 'Вторая'):
            LadderOffer.objects.filter(pk=self._sent(intro=intro).pk).update(status=LadderOffer.STATUS_ACCEPTED)
        self.assertTrue(author_is_trusted(self.author))

    def test_limits_and_checks(self, send_admin):
        with self.assertRaisesMessage(AbyssError, 'не ваше'):
            request_publication('ladder', self._draft(), self.player)
        placeholder = create_offer(self.author)
        with self.assertRaises(AbyssError):
            request_publication('ladder', placeholder, self.author)
        request_publication('ladder', self._draft(intro='1'), self.author)
        request_publication('ladder', self._draft(intro='2'), self.author)
        with self.assertRaisesMessage(AbyssError, 'Дождитесь'):
            request_publication('ladder', self._draft(intro='3'), self.author)

    def test_only_a_draft_can_be_put_in(self, send_admin):
        sent = self._sent(intro='Ждёт решения')
        with self.assertRaisesMessage(AbyssError, 'только черновик'):
            request_publication('ladder', sent, self.author)
        LadderOffer.objects.filter(pk=sent.pk).update(status=LadderOffer.STATUS_ACCEPTED)
        with self.assertRaisesMessage(AbyssError, 'только черновик'):
            request_publication('ladder', LadderOffer.objects.get(pk=sent.pk), self.author)

        published = self._published(intro='Уже в Бездне')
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
    def test_offer_keyboard_has_the_abyss_only_for_kinds_it_takes(self):
        ladder_rows = offer_keyboard('ladder', 7)['inline_keyboard']
        self.assertEqual(ladder_rows[1][0]['callback_data'], 'offer:ladder.abyss:7')
        self.assertEqual(len(offer_keyboard('censorly', 7)['inline_keyboard']), 1)

    @patch(API + '.edit_message_reply_markup')
    @patch(API + '.answer_callback_query')
    def test_offer_button_publishes_or_invites(self, answer, edit_markup):
        handle_offer_callback('ladder.abyss', self._sent(fallback=True).pk, 'cb', 1, 2)
        answer.assert_called_with('cb', '🕳 В Бездне')
        self.assertEqual(edit_markup.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['text'], '🕳 В Бездне')

        handle_offer_callback('ladder.abyss', self._sent(intro='Без согласия').pk, 'cb', 1, 3)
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
        self._send(self._draft(intro='Вторая'), {})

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
        liked = self._published(intro='Любимая')
        fresh = self._published(intro='Свежая')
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
        self.assertEqual(best[0].play_url, '/ladder/{}/'.format(liked.share_hash))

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
        self.assertEqual((row.likes, row.dislikes, row.solves), (0, 1, 1))

        self._complete(offer, self.player)
        row = catalog()['rows'][0]
        self.assertEqual((row.likes, row.dislikes, row.solves), (1, 1, 2))

    def test_publishing_credits_the_author(self):
        offer = self._published()
        self.assertTrue(offer.task_group.authors.filter(user=self.author).exists())

    def test_the_hub_does_not_offer_authors_their_own_puzzles(self):
        self._published(intro='Своя')
        self.assertEqual(hub_teaser(user=self.author), [])
        self.assertEqual([row.title for row in hub_teaser(user=self.player)], ['Своя'])

    @override_settings(ABYSS_CATALOG_CACHE_SECONDS=60)
    def test_shared_rows_are_cached_until_the_catalog_changes(self):
        from django.core.cache import cache

        from games.abyss.catalog import CACHE_KEY

        cache.delete(CACHE_KEY)
        offer = self._published()
        self.assertEqual(len(catalog()['rows']), 1)
        with self.assertNumQueries(2):  # только прогресс посетителя
            catalog(user=self.player)
        with self.captureOnCommitCallbacks(execute=True):
            withdraw('ladder', offer, self.author)
        self.assertEqual(catalog()['rows'], [])

    def test_next_prefers_the_same_kind_and_skips_solved_and_own(self):
        from games.abyss.catalog import next_entry

        current, solved, other = (self._published(intro=t) for t in ('Эта', 'Решённая', 'Другая'))
        self._complete(solved, self.player)
        following = next_entry(self._entry(current).pk, user=self.player)
        self.assertEqual(following.title, 'Другая')
        self._complete(other, self.player)
        self.assertIsNone(next_entry(self._entry(current).pk, user=self.player))
        self.assertIsNone(next_entry(self._entry(current).pk, user=self.author))

    def test_new_puzzles_rank_above_clearly_bad_ones(self):
        bad = self._published(intro='Неудачная')
        self._published(intro='Новая')
        for n in range(6):
            user = User.objects.create_user('bad{}'.format(n), password='x')
            self._like(bad, user, value=1 if n == 0 else -1)
            self._complete(bad, user)
        self.assertEqual([row.title for row in catalog(sort=SORT_BEST)['rows']], ['Новая', 'Неудачная'])

    def test_author_sees_how_players_take_the_puzzle(self):
        from games.abyss.views import offer_row

        offer = self._published()
        self.assertEqual(offer_row('ladder', offer)['abyss']['hint'], 'Пока никто не решил.')
        voters = [User.objects.create_user('fan{}'.format(n), password='x') for n in range(3)]
        for user in voters:
            self._like(offer, user)
            self._complete(offer, user)
        self.assertEqual(offer_row('ladder', offer)['abyss']['hint'], 'Решили: 3. Лайков 100% из 3 голосов.')

    def test_only_published_entries_are_listed(self):
        offer = self._published()
        publish_offer('ladder', self._sent(intro='Приглашение'))
        AbyssEntry.objects.filter(offer_id=offer.pk).update(status=AbyssEntry.STATUS_HIDDEN)
        self.assertEqual(catalog()['rows'], [])

    def test_hub_teaser_keeps_the_newest_and_skips_solved(self):
        offers = [self._published(intro='№{}'.format(n)) for n in range(4)]
        self._complete(offers[3], self.player)
        titles = [row.title for row in hub_teaser(user=self.player)]
        self.assertEqual(len(titles), 3)
        self.assertNotIn('№3', titles)
        self.assertIn('№2', titles)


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
        offer = self._published(intro='Эта')
        self._published(intro='Следующая')
        page = self._page(offer, self.staff)
        self.assertContains(page, 'data-abyss-plaque')
        self.assertContains(page, 'Из Бездны')
        self.assertContains(page, 'Выложено без редактуры.')
        self.assertContains(page, 'Следующее из Бездны')
        self.assertContains(page, 'Лесенка: Следующая')
        self.assertEqual(page.context['back_url'], '/abyss/')

        self.assertNotContains(self._page(offer, self.player), 'data-abyss-plaque')

    @override_settings(ABYSS_PUBLIC=True)
    def test_author_keeps_their_back_link_and_drafts_have_no_plaque(self):
        offer = self._published()
        page = self._page(offer, self.author)
        self.assertContains(page, 'data-abyss-plaque')
        self.assertEqual(page.context['back_url'], '/create_ladder/')
        self.assertContains(page, 'Вся Бездна')  # своё не предлагаем, больше нечего

        self.assertNotContains(self._page(self._draft(intro='Черновик'), self.player), 'data-abyss-plaque')


class PublishCommandTests(AbyssTestBase):
    def test_dry_run_then_apply(self):
        consented = self._sent(fallback=True)
        asked = self._sent(intro='Без согласия')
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
        publish_offer('ladder', self._sent(intro='Без согласия'))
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
        offer = self._published(intro='Тонет')
        self._published(intro='Держится')
        for user in self._voters(8, -1):
            self._like(offer, user, value=-1)
            self._complete(offer, user)

        rows = catalog()
        self.assertEqual([row.title for row in rows['rows']], ['Держится'])
        self.assertEqual(rows['sunk_count'], 1)
        self.assertEqual([row.title for row in catalog(sunk=True)['rows']], ['Тонет'])
        self.assertNotIn('Тонет', [row.title for row in hub_teaser(user=self.player)])

        staff = Client()
        staff.force_login(self.staff)
        self.assertContains(staff.get('/abyss/'), 'Утонувшие (1)')
        self.assertContains(staff.get('/abyss/?sunk=1'), 'Тонет')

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
        self.assertEqual(item['url'], '/ladder/{}/'.format(offer.share_hash))


class NavDotTests(AbyssTestBase):
    def test_nav_item_carries_the_latest_publication(self):
        staff = Client()
        staff.force_login(self.staff)
        self.assertContains(staff.get('/abyss/'), 'data-abyss-latest=""')
        self._published()
        latest = self._entry(LadderOffer.objects.get()).published_at
        self.assertContains(staff.get('/abyss/'), 'data-abyss-latest="{}"'.format(
            latest.strftime('%Y-%m-%dT%H:%M:%S'),
        ))
