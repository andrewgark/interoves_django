"""Бездна: публикация предложений, кнопка в админ-чате, каталог и видимость."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings

from games.abyss.catalog import SORT_BEST, SORT_NEW, catalog, hub_teaser, wilson_lower_bound
from games.abyss.service import AbyssError, publish_offer
from games.club.offers.ladder import create_offer, send_offer, update_offer_content
from games.models import AbyssEntry, LadderOffer, Like, PlayerCompletedGame, Profile, Task
from games.notifications.models import Notification
from games.ops.analytics.events import game_instance_id_for_task_group
from games.ops.telegram.bot.offers import handle_offer_callback, offer_keyboard
from games.tests.test_offer_ladder import _ensure_reference_rows, _ensure_social_apps, _make_ladder_game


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

    def _sent_ladder(self, *, intro='Столицы наоборот', words=('КОТ', 'РОТ', 'РОД')):
        offer = create_offer(self.author)
        update_offer_content(
            offer, words=list(words), hints=['подсказка'] * (len(words) - 1),
            intro=intro, author='Анна Автор', comment='', mixed_script=False,
        )
        return send_offer(LadderOffer.objects.get(pk=offer.pk))

    def _like(self, offer, user, value=1):
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Like.manager.set_actor_reaction(task, value, user=user)

    def _complete(self, offer, user):
        PlayerCompletedGame.objects.create(
            user=user, game=self.game, task_group=offer.task_group, game_kind='ladder',
            game_instance_id=game_instance_id_for_task_group(self.game, offer.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )


class PublishOfferTests(AbyssTestBase):
    def test_sent_offer_goes_to_the_abyss(self):
        offer = publish_offer('ladder', self._sent_ladder(), by=self.staff)

        self.assertEqual(offer.status, LadderOffer.STATUS_ABYSS)
        self.assertEqual(offer.status_label, 'В Бездне')
        self.assertFalse(offer.can_author_edit())
        entry = AbyssEntry.objects.get(kind='ladder', offer_id=offer.pk)
        self.assertEqual(entry.status, AbyssEntry.STATUS_PUBLISHED)
        self.assertEqual(entry.task_group_id, offer.task_group_id)
        self.assertEqual(entry.author, self.author)
        self.assertEqual(entry.published_by, self.staff)
        self.assertIsNotNone(entry.published_at)

    def test_only_a_sent_offer_can_go(self):
        draft = create_offer(self.author)
        with self.assertRaisesMessage(AbyssError, 'только отправленное'):
            publish_offer('ladder', draft)
        offer = publish_offer('ladder', self._sent_ladder())
        with self.assertRaisesMessage(AbyssError, 'Уже в Бездне'):
            publish_offer('ladder', offer)
        self.assertEqual(AbyssEntry.objects.count(), 1)

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(AbyssError):
            publish_offer('censorly', self._sent_ladder())

    def test_author_hears_only_once_the_abyss_is_public(self):
        with self.captureOnCommitCallbacks(execute=True):
            publish_offer('ladder', self._sent_ladder())
        self.assertFalse(Notification.objects.filter(user=self.author, kind='offer.abyss').exists())

        with override_settings(ABYSS_PUBLIC=True), self.captureOnCommitCallbacks(execute=True):
            publish_offer('ladder', self._sent_ladder(intro='Вторая'))
        notification = Notification.objects.get(user=self.author, kind='offer.abyss')
        self.assertEqual(notification.payload['game'], 'ladder')


class TelegramAbyssButtonTests(AbyssTestBase):
    def test_keyboard_offers_the_abyss_only_for_kinds_it_takes(self):
        ladder_rows = offer_keyboard('ladder', 7)['inline_keyboard']
        self.assertEqual(ladder_rows[1][0]['callback_data'], 'offer:ladder.abyss:7')
        censorly_rows = offer_keyboard('censorly', 7)['inline_keyboard']
        self.assertEqual(len(censorly_rows), 1)

    @patch('games.ops.telegram.transport.api.edit_message_reply_markup')
    @patch('games.ops.telegram.transport.api.answer_callback_query')
    def test_button_publishes_and_marks_the_message(self, answer, edit_markup):
        offer = self._sent_ladder()

        handle_offer_callback('ladder.abyss', offer.pk, 'cb', 1, 2)

        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ABYSS)
        answer.assert_called_once_with('cb', '🕳 В Бездне')
        markup = edit_markup.call_args.kwargs['reply_markup']
        self.assertEqual(markup['inline_keyboard'][0][0]['text'], '🕳 В Бездне')

    @patch('games.ops.telegram.transport.api.edit_message_reply_markup')
    @patch('games.ops.telegram.transport.api.answer_callback_query')
    def test_second_tap_says_it_is_already_there(self, answer, edit_markup):
        offer = publish_offer('ladder', self._sent_ladder())

        handle_offer_callback('ladder.abyss', offer.pk, 'cb', 1, 2)

        answer.assert_called_once_with('cb', 'Уже в Бездне', show_alert=True)
        edit_markup.assert_not_called()


class CatalogTests(AbyssTestBase):
    def test_wilson_ranks_many_likes_above_a_single_one(self):
        self.assertEqual(wilson_lower_bound(0, 0), 0.0)
        self.assertGreater(wilson_lower_bound(40, 5), wilson_lower_bound(1, 0))
        self.assertGreater(wilson_lower_bound(3, 0), wilson_lower_bound(3, 3))

    def test_rows_sort_filter_and_progress(self):
        liked = publish_offer('ladder', self._sent_ladder(intro='Любимая'))
        fresh = publish_offer('ladder', self._sent_ladder(intro='Свежая'))
        for user in (self.player, self.staff, self.author):
            self._like(liked, user)
        self._complete(liked, self.player)

        best = catalog(sort=SORT_BEST, user=self.staff)['rows']
        self.assertEqual([row.title for row in best], ['Любимая', 'Свежая'])
        self.assertEqual(best[0].like_percent, 100)
        self.assertEqual(best[0].solves, 1)
        self.assertIsNone(best[1].like_percent)
        self.assertEqual(best[0].author, 'Анна Автор')
        self.assertEqual(best[0].play_url, '/ladder/{}/'.format(liked.share_hash))

        newest = catalog(sort=SORT_NEW, user=self.staff)['rows']
        self.assertEqual(newest[0].entry_id, AbyssEntry.objects.get(offer_id=fresh.pk).pk)

        mine = catalog(hide_solved=True, user=self.player)
        self.assertEqual([row.title for row in mine['rows']], ['Свежая'])
        self.assertEqual(mine['solved_hidden'], 1)
        self.assertEqual(mine['chips'][0]['count'], 2)

    def test_hidden_entries_stay_out(self):
        offer = publish_offer('ladder', self._sent_ladder())
        AbyssEntry.objects.filter(offer_id=offer.pk).update(status=AbyssEntry.STATUS_HIDDEN)
        self.assertEqual(catalog()['rows'], [])

    def test_hub_teaser_keeps_the_newest_and_skips_solved(self):
        offers = [publish_offer('ladder', self._sent_ladder(intro='№{}'.format(n))) for n in range(4)]
        self._complete(offers[3], self.player)
        titles = [row.title for row in hub_teaser(user=self.player)]
        self.assertEqual(len(titles), 3)
        self.assertNotIn('№3', titles)
        self.assertIn('№2', titles)


class VisibilityTests(AbyssTestBase):
    def test_page_is_staff_only_until_launch(self):
        publish_offer('ladder', self._sent_ladder())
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
        publish_offer('ladder', self._sent_ladder())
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
            publish_offer('ladder', self._sent_ladder())
            context = _hub_abyss_context(request)
        self.assertTrue(context['show_abyss'])
        self.assertEqual(context['abyss_teaser'][0].title, 'Столицы наоборот')


class PublishCommandTests(AbyssTestBase):
    def test_dry_run_then_apply(self):
        from io import StringIO

        from django.core.management import call_command

        offer = self._sent_ladder()
        out = StringIO()
        call_command('abyss_publish', 'ladder', str(offer.pk), stdout=out)
        self.assertFalse(AbyssEntry.objects.exists())
        call_command('abyss_publish', 'ladder', str(offer.pk), '--apply', stdout=out)
        call_command('abyss_publish', 'ladder', str(offer.pk), '--apply', stdout=out)
        self.assertEqual(AbyssEntry.objects.get().offer_id, offer.pk)
        self.assertIn('Уже в Бездне', out.getvalue())
