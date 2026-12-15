"""Tests for user ladder offers (/create_ladder, share hash, accept)."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from games.club.offers.ladder import (
    accept_offer,
    create_offer,
    request_revision,
    send_offer,
    update_offer_content,
)
from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.daily.catalog.ladder import LADDER_GAME_ID, LADDER_PUBLISH_START_TAG
from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    Game,
    GameTaskGroup,
    HTMLPage,
    LadderOffer,
    Like,
    PlayerCompletedGame,
    Profile,
    Project,
    RaddleUiState,
    Task,
    Team,
)
from games.ops.analytics.events import game_instance_id_for_task_group


def _ensure_reference_rows():
    Project.objects.get_or_create(pk='main', defaults={})
    Project.objects.get_or_create(pk='sections', defaults={})
    CheckerType.objects.get_or_create(pk='raddle')
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})


def _make_ladder_game():
    project = Project.objects.get(pk='sections')
    game, _ = Game.objects.get_or_create(
        pk=LADDER_GAME_ID,
        defaults={
            'name': 'Лесенка',
            'author': 'test',
            'project': project,
            'is_ready': True,
            'is_playable': True,
            'is_tournament': False,
            'requires_ticket': False,
        },
    )
    tags = dict(game.tags or {})
    tags[LADDER_PUBLISH_START_TAG] = '2099-01-01T00:00:00+03:00'
    game.tags = tags
    game.project = project
    game.is_ready = True
    game.is_playable = True
    game.is_tournament = False
    game.requires_ticket = False
    game.save()
    return game


def _ensure_social_apps():
    from allauth.socialaccount.models import SocialApp
    from django.contrib.sites.models import Site

    site = Site.objects.get_current()
    for provider in ('google', 'vk', 'yandex'):
        app, _ = SocialApp.objects.get_or_create(
            provider=provider,
            defaults={'name': provider, 'client_id': 'test', 'secret': 'test'},
        )
        app.sites.add(site)


class LadderOfferFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        _ensure_social_apps()
        cls.game = _make_ladder_game()
        cls.user = User.objects.create_user('author', password='x')
        Profile.objects.create(
            user=cls.user,
            first_name='Анна',
            last_name='Автор',
            telegram_handle='anna_author',
            telegram_verified=True,
        )
        cls.other = User.objects.create_user('other', password='x')
        Profile.objects.create(
            user=cls.other,
            first_name='Оля',
            last_name='Другая',
            telegram_handle='olya',
            telegram_verified=True,
        )
        cls.staff = User.objects.create_user('staff', password='x', is_staff=True)
        Profile.objects.create(
            user=cls.staff, first_name='S', last_name='T',
            telegram_handle='staff', telegram_verified=True,
        )
        Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)[0].user_set.add(cls.staff)

    def test_profile_gate_blocks_without_telegram(self):
        self.user.profile.telegram_handle = ''
        self.user.profile.save(update_fields=['telegram_handle'])
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_ladder/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['profile_ready'])

    def test_typed_handle_is_not_a_link_and_decline_clears_it(self):
        self.user.profile.telegram_verified = False
        self.user.profile.telegram_handle = 'typednick'
        self.user.profile.save(update_fields=['telegram_verified', 'telegram_handle'])
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_ladder/')
        self.assertFalse(resp.context['profile_ready'])
        self.assertContains(resp, 'Привязать Telegram?')
        self.assertContains(resp, '@typednick')
        self.assertNotContains(resp, 'name="telegram_handle"')
        posted = c.post('/create_ladder/', {
            'action': 'save_profile',
            'first_name': 'Анна',
            'last_name': 'Автор',
            'telegram_handle': 'someoneelse',
        })
        self.assertEqual(posted.status_code, 200)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.telegram_handle, 'typednick')
        cleared = c.post('/profile/telegram-handle/dismiss/', {'next': '/create_ladder/'})
        self.assertRedirects(cleared, '/create_ladder/', fetch_redirect_response=False)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.telegram_handle, '')

    def test_dismiss_does_not_clear_verified_handle(self):
        c = Client()
        c.force_login(self.user)
        resp = c.post('/profile/telegram-handle/dismiss/', {'next': 'https://evil.example/phish'})
        self.assertRedirects(resp, '/profile/', fetch_redirect_response=False)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.telegram_handle, 'anna_author')
        self.assertTrue(self.user.profile.telegram_verified)

    def test_create_page_explains_daily_offer(self):
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_ladder/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['profile_ready'])
        self.assertContains(
            resp,
            'предлагать сделать одной из ежедневных',
        )
        self.assertContains(resp, 'Предложить опубликовать')
        self.assertNotContains(resp, 'предлагать Андрею')
        self.assertNotContains(resp, 'Отправить Андрею')
        self.assertContains(resp, 'offer_draft_autosave.js')
        self.assertContains(resp, 'Автосохранение включено')

    def test_offer_ladder_url_redirects(self):
        c = Client()
        c.force_login(self.user)
        resp = c.get('/offer_ladder/')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/create_ladder/')

    def test_create_send_accept_keeps_task_and_attempts(self):
        offer = create_offer(self.user)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['к→р', 'т→д'],
            intro='',
            author='Анна Автор',
            comment='пожалуйста',
            mixed_script=False,
        )
        # Attempt + like before accept
        Attempt.manager.create(
            task=task,
            game=self.game,
            user=self.other,
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Partial',
        )
        Like.manager.create(task=task, user=self.other, value=1)

        send_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_SENT)

        accept_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ACCEPTED)
        self.assertIsNotNone(offer.accepted_link_id)
        self.assertEqual(offer.accepted_link.task_group_id, offer.task_group_id)
        self.assertEqual(Task.objects.filter(task_group=offer.task_group).count(), 1)
        self.assertEqual(
            list(offer.task_group.authors.values_list('user_id', flat=True)),
            [self.user.pk],
        )
        from games.console.games.ladder import get_ladder_detail, list_ladder_rows
        from games.ops.telegram.links import task_play_url
        row = next(item for item in list_ladder_rows() if item.link_id == offer.accepted_link_id)
        self.assertEqual(row.site_url, offer.play_url())
        self.assertEqual(get_ladder_detail(offer.accepted_link_id)['site_url'], offer.play_url())
        self.assertIn(offer.share_hash, task_play_url(self.game, task))
        self.assertEqual(Attempt.manager.filter(task=task, game=self.game).count(), 1)
        self.assertEqual(Like.manager.filter(task=task).count(), 1)

    def test_hash_page_public(self):
        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['ДОМ', 'СОМ'],
            hints=['д→с'],
            author='Анна',
        )
        c = Client()
        resp = c.get('/ladder/{}/'.format(offer.share_hash))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-task-label="Лесенка: Анна"')
        resp_r = c.get('/ladder/{}/results/'.format(offer.share_hash))
        self.assertEqual(resp_r.status_code, 200)

    def test_draft_share_link_runs_the_solve_timer(self):
        from uuid import uuid4

        from games.models import DailySolveTiming

        offer = create_offer(self.user)
        update_offer_content(offer, words=['ДОМ', 'СОМ'], hints=['д→с'], author='Анна')
        player = Client()
        player.force_login(self.other)
        timing_url = '/ladder/{}/timing/'.format(offer.share_hash)
        page = player.get(offer.play_url())
        self.assertContains(page, timing_url)

        response = player.post(
            timing_url,
            data=json.dumps({
                'action': 'start', 'session_id': str(uuid4()), 'event_id': 'e1', 'seq': 1,
            }),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(DailySolveTiming.objects.filter(
            user=self.other, game=self.game, task_group=offer.task_group,
        ).exists())

    def test_numeric_share_hash_opens_the_play_page(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ДОМ', 'СОМ'], hints=['д→с'], author='Анна')
        offer.share_hash = '6824270918737837'
        offer.save(update_fields=['share_hash'])
        c = Client()
        resp = c.get('/ladder/6824270918737837/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-task-label="Лесенка: Анна"')
        missing = c.get('/ladder/6824270918737838/')
        self.assertEqual(missing.status_code, 404)

    def test_create_offer_uses_new_placeholders(self):
        offer = create_offer(self.user)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        payload = json.loads(task.checker_data)
        self.assertEqual(payload['words'], ['ОДИН', 'ДВА'])

    def test_author_cannot_edit_after_send(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ААА', 'БББ'], hints=['x'], author='A')
        send_offer(offer)
        c = Client()
        c.force_login(self.user)
        resp = c.post(
            '/create_ladder/{}/'.format(offer.pk),
            data=json.dumps({
                'words': ['XXX', 'YYY'],
                'hints': ['z'],
                'intro': '',
                'author': 'A',
                'comment': '',
                'mixed_script': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

    def test_form_saves_title_and_old_tabs_keep_it(self):
        offer = create_offer(self.user)
        c = Client()
        c.force_login(self.user)
        body = {
            'words': ['КОТ', 'РОТ'], 'hints': ['x'], 'intro': 'Описание',
            'author': 'A', 'comment': '', 'mixed_script': False,
        }

        def post(**extra):
            resp = c.post(
                '/create_ladder/{}/'.format(offer.pk),
                data=json.dumps(dict(body, **extra)), content_type='application/json',
            )
            self.assertEqual(resp.status_code, 200)
            task = Task.objects.get(task_group=offer.task_group, number='1')
            return resp.json()['offer']['title'], (task.tags or {}).get('title')

        self.assertEqual(post(title=' Кошачья '), ('Кошачья', 'Кошачья'))
        # Вкладка, открытая до появления поля, название не стирает.
        self.assertEqual(post(), ('Кошачья', 'Кошачья'))
        self.assertEqual(post(title=''), ('', None))

    def test_send_rejects_default_placeholders(self):
        offer = create_offer(self.user)
        with self.assertRaisesMessage(Exception, 'Замените слова-заглушки на настоящую лесенку'):
            send_offer(offer)

    def test_request_revision_unlocks_draft(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ААА', 'БББ'], hints=['x'], author='A')
        send_offer(offer)
        request_revision(offer, admin_note='поправьте подсказку')
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        self.assertEqual(offer.admin_note, 'поправьте подсказку')
        self.assertTrue(offer.can_author_edit())

    def test_reset_offer_clears_author_and_active_team_progress(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ААА', 'БББ'], hints=['x'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        team = Team.objects.create(name='offer-reset-team')
        self.user.profile.team_on = team
        self.user.profile.save(update_fields=['team_on'])
        Attempt.manager.create(
            task=task, game=self.game, user=self.user, text='БББ', status='Ok', points=1,
        )
        Attempt.manager.create(
            task=task, game=self.game, team=team, text='БББ', status='Ok', points=1,
        )
        old_revision = task.attempt_revision
        RaddleUiState.objects.create(
            task=task, game=self.game, user=self.user, game_mode='general',
            drafts={'1': 'ААА'},
        )
        RaddleUiState.objects.create(
            task=task, game=self.game, team=team, game_mode='general',
            drafts={'1': 'БББ'},
        )

        client = Client()
        client.force_login(self.user)
        response = client.post(
            reverse('ui_create_ladder_reset', kwargs={'offer_id': offer.pk}),
            HTTP_X_INTEROVES_PLAY_MODE='team',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['deleted_attempts'], 2)
        self.assertFalse(Attempt.manager.filter(task=task, user=self.user).exists())
        self.assertFalse(Attempt.manager.filter(task=task, team=team).exists())
        self.assertFalse(RaddleUiState.objects.filter(task=task, user=self.user).exists())
        self.assertFalse(RaddleUiState.objects.filter(task=task, team=team).exists())
        task.refresh_from_db()
        self.assertEqual(task.attempt_revision, old_revision)

    def test_reset_offer_clears_completion_and_allows_sending_again(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        PlayerCompletedGame.objects.create(
            user=self.user,
            game=self.game,
            task_group=offer.task_group,
            game_kind='ladder',
            game_instance_id=game_instance_id_for_task_group(self.game, offer.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )

        client = Client()
        client.force_login(self.user)
        reset = client.post(
            reverse('ui_create_ladder_reset', kwargs={'offer_id': offer.pk}),
            HTTP_X_INTEROVES_PLAY_MODE='personal',
        )

        self.assertEqual(reset.status_code, 200)
        self.assertFalse(
            PlayerCompletedGame.objects.filter(
                user=self.user, game=self.game, task_group=offer.task_group,
            ).exists()
        )
        response = client.post(
            '/send_attempt/{}/'.format(task.pk),
            {
                'game_id': LADDER_GAME_ID,
                'word_index': '1',
                'word': 'РОТ',
            },
            HTTP_X_INTEROVES_PLAY_MODE='personal',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')

    def test_editing_same_sized_ladder_clears_all_actor_progress(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ААА', 'БББ'], hints=['x'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        team = Team.objects.create(name='offer-edit-team')
        Attempt.manager.create(
            task=task, game=self.game, user=self.user, text='БББ', status='Ok', points=1,
        )
        Attempt.manager.create(
            task=task, game=self.game, team=team, text='БББ', status='Ok', points=1,
        )
        RaddleUiState.objects.create(
            task=task, game=self.game, user=self.user, game_mode='general',
            drafts={'1': 'ААА'},
        )
        RaddleUiState.objects.create(
            task=task, game=self.game, team=team, game_mode='general',
            drafts={'1': 'БББ'},
        )

        update_offer_content(
            offer, words=['ААА', 'ВВВ'], hints=['a→v'], author='A',
            reset_actor_user=self.user,
        )

        self.assertFalse(Attempt.manager.filter(task=task).exists())
        self.assertFalse(RaddleUiState.objects.filter(task=task).exists())

    def test_support_accept_endpoint(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        c = Client()
        c.force_login(self.staff)
        resp = c.post('/support/ladders/offers/{}/accept/'.format(offer.pk))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ACCEPTED)
        self.assertTrue(
            GameTaskGroup.objects.filter(game=self.game, task_group=offer.task_group).exists()
        )

    def test_support_save_keeps_title_through_accept(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        c = Client()
        c.force_login(self.staff)
        resp = c.post(
            reverse('support:ladders_offer_save', kwargs={'offer_id': offer.pk}),
            data=json.dumps({'words': ['ЛЕС', 'БЕС'], 'hints': ['л→б'], 'author': 'A', 'title': 'Лесная'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        accept_offer(LadderOffer.objects.get(pk=offer.pk))
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self.assertEqual(task.tags.get('title'), 'Лесная')

    def test_other_user_cannot_access_offer_api(self):
        offer = create_offer(self.user)
        c = Client()
        c.force_login(self.other)
        resp = c.get('/create_ladder/{}/'.format(offer.pk))
        self.assertEqual(resp.status_code, 404)

    def test_owner_get_on_offer_api_redirects_to_list_page(self):
        # Notification links used to point at this JSON endpoint.
        offer = create_offer(self.user)
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_ladder/{}/'.format(offer.pk))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/create_ladder/#offer-{}'.format(offer.pk))

    def test_hash_page_allows_send_attempt_before_accept(self):
        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ'],
            hints=['к→р'],
            author='Анна',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        c = Client()
        c.force_login(self.other)
        resp = c.post(
            '/send_attempt/{}/'.format(task.pk),
            {
                'game_id': LADDER_GAME_ID,
                'word_index': '1',
                'word': 'РОТ',
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertNotEqual(data.get('status'), 'ambiguous_game')
        self.assertNotEqual(data.get('status'), 'no_access')

    @override_settings(CLUB_ARCHIVE_GATING_ENABLED=True)
    def test_other_player_can_solve_archived_accepted_offer_by_hash(self):
        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='Анна')
        send_offer(offer)
        accept_offer(offer, at_number=1)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        client = Client()
        client.force_login(self.other)
        self.assertEqual(client.get(offer.play_url()).status_code, 200)

        payload = {'game_id': LADDER_GAME_ID, 'word_index': '1', 'word': 'РОТ'}
        url = '/send_attempt/{}/'.format(task.pk)
        self.assertEqual(client.post(url, payload).json()['status'], 'no_access')
        self.assertEqual(
            client.post(url, dict(payload, offer_share='0' * 16)).json()['status'],
            'no_access',
        )
        other_offer = create_offer(self.user)
        self.assertEqual(
            client.post(url, dict(payload, offer_share=other_offer.share_hash)).json()['status'],
            'no_access',
        )
        ui_url = '/send_raddle_ui/{}/'.format(task.pk)
        ui_payload = {'game_id': LADDER_GAME_ID, 'drafts': json.dumps({'1': 'РО'})}
        self.assertEqual(client.post(ui_url, ui_payload).json()['status'], 'no_access')
        self.assertEqual(
            client.post(ui_url, dict(ui_payload, offer_share=offer.share_hash)).json()['status'],
            'ok',
        )
        result = client.post(url, dict(payload, offer_share=offer.share_hash)).json()
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(Attempt.manager.filter(task=task, user=self.other).exists())

    def _schedule_slot(self, number, words, *, authors):
        """A ladder in the schedule with no offer behind it, written by ``authors``."""
        offer = create_offer(self.staff)
        update_offer_content(offer, words=words, hints=['подсказка'], author='')
        send_offer(offer)
        accept_offer(offer)
        LadderOffer.objects.filter(pk=offer.pk).delete()
        offer.task_group.authors.set([user.profile for user in authors])
        link = GameTaskGroup.objects.get(game=self.game, task_group_id=offer.task_group_id)
        link.number = str(number)
        link.save(update_fields=['number'])
        return link

    def test_create_page_lists_published_ladders_the_player_wrote_without_offer(self):
        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        mine = self._schedule_slot(3, ['КОТ', 'РОТ'], authors=[self.user, self.other])
        self._schedule_slot(90000, ['ДОМ', 'СОМ'], authors=[self.user])  # not out yet
        self._schedule_slot(4, ['ЛЕС', 'ВЕС'], authors=[self.other])
        own_offer = create_offer(self.user)
        update_offer_content(own_offer, words=['МАК', 'РАК'], hints=['м→р'], author='Анна')
        send_offer(own_offer)
        accept_offer(own_offer)
        own_offer.task_group.authors.set([self.user.profile])

        c = Client()
        c.force_login(self.user)
        rows = c.get('/create_ladder/').context['offers_json']

        self.assertEqual([row['id'] for row in rows], [own_offer.pk, 'slot-{}'.format(mine.pk)])
        slot = rows[1]
        self.assertEqual(slot['play_url'], '/ladder/{}/'.format(mine.share_hash))
        self.assertEqual(slot['production_number'], 3)
        self.assertEqual(slot['words'], ['КОТ', 'РОТ'])
        self.assertFalse(slot['can_edit'])

    @override_settings(CLUB_ARCHIVE_GATING_ENABLED=True)
    def test_other_player_can_solve_archived_schedule_slot_by_slot_hash(self):
        """A ladder made directly in the schedule shares its slot hash instead."""
        from games.sections.placement_share import allocate_share_hash

        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='Анна')
        send_offer(offer)
        accept_offer(offer, at_number=1)
        LadderOffer.objects.filter(pk=offer.pk).delete()
        link = GameTaskGroup.objects.get(game=self.game, task_group_id=offer.task_group_id)
        link.share_hash = allocate_share_hash()
        link.save(update_fields=['share_hash'])
        task = Task.objects.get(task_group=link.task_group, number='1')
        client = Client()
        client.force_login(self.other)
        self.assertEqual(client.get('/ladder/1/').status_code, 403)
        self.assertEqual(client.get('/ladder/{}/'.format(link.share_hash)).status_code, 200)

        payload = {'game_id': LADDER_GAME_ID, 'word_index': '1', 'word': 'РОТ'}
        url = '/send_attempt/{}/'.format(task.pk)
        self.assertEqual(client.post(url, payload).json()['status'], 'no_access')
        self.assertEqual(
            client.post(url, dict(payload, offer_share='0' * 16)).json()['status'],
            'no_access',
        )
        result = client.post(url, dict(payload, offer_share=link.share_hash)).json()
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(Attempt.manager.filter(task=task, user=self.other).exists())

    def test_delete_accepted_slot_keeps_offer_task(self):
        from games.console.games.ladder import delete_ladder

        offer = create_offer(self.user)
        update_offer_content(offer, words=['ДОМ', 'СОМ'], hints=['д→с'], author='A')
        send_offer(offer)
        accept_offer(offer)
        offer.refresh_from_db()
        link_id = offer.accepted_link_id
        task_id = Task.objects.get(task_group=offer.task_group).pk
        delete_ladder(link_id)
        offer.refresh_from_db()
        self.assertIsNone(offer.accepted_link_id)
        self.assertEqual(offer.status, LadderOffer.STATUS_SENT)
        self.assertTrue(Task.objects.filter(pk=task_id).exists())
        self.assertTrue(LadderOffer.objects.filter(pk=offer.pk).exists())

    def test_hash_stays_public_after_accept_while_numeric_url_is_embargoed(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=100)
        offer.refresh_from_db()
        c = Client()

        # The opaque share URL remains public after the offer enters the schedule.
        resp = c.get('/ladder/{}/'.format(offer.share_hash))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp,
            'data-task-label="Лесенка №{}"'.format(offer.accepted_link.number),
        )
        resp_r = c.get('/ladder/{}/results/'.format(offer.share_hash))
        self.assertEqual(resp_r.status_code, 200)

        # The future numeric URL still does not reveal the scheduled ladder.
        numeric_resp = c.get('/ladder/100/')
        self.assertEqual(numeric_resp.status_code, 404)
        numeric_results_resp = c.get('/ladder/100/results/')
        self.assertEqual(numeric_results_resp.status_code, 404)

    def test_accepted_share_page_keeps_the_replay_session(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=101)
        offer.refresh_from_db()
        # The player solved the ladder themselves: a completion row alone may
        # be their team's solve (see _official_exists).
        ChainTaskState.objects.create(
            task=Task.objects.get(task_group=offer.task_group, number='1'),
            game=self.game,
            user=self.other,
            game_mode='general',
            state=json.dumps({'solved_indices': [0, 1]}),
        )
        PlayerCompletedGame.objects.create(
            user=self.other,
            game=self.game,
            task_group=offer.task_group,
            game_kind='ladder',
            game_instance_id=game_instance_id_for_task_group(self.game, offer.task_group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )
        replay_url = '/ladder/{}/replay/'.format(offer.share_hash)
        exit_url = replay_url + 'exit/'

        author = Client()
        author.force_login(self.user)
        author_page = author.get(offer.play_url())
        self.assertContains(author_page, 'Полностью сбросить решение')
        self.assertNotContains(author_page, replay_url)

        player = Client()
        player.force_login(self.other)
        before = player.get(offer.play_url())
        self.assertContains(before, replay_url)
        self.assertNotContains(before, exit_url)

        started = player.post(replay_url)
        self.assertEqual(started.status_code, 302)
        self.assertEqual(started['Location'], offer.play_url())
        during = player.get(offer.play_url())
        self.assertContains(during, exit_url)
        self.assertNotContains(during, 'Полностью сбросить решение')

    def test_published_share_link_runs_the_daily_timer(self):
        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=7)
        offer.refresh_from_db()

        page = Client().get(offer.play_url())
        self.assertContains(page, '/ladder/{}/timing/'.format(offer.share_hash))
        self.assertNotContains(page, 'сохранилось между окнами')

        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2099-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        future = Client().get(offer.play_url())
        self.assertNotContains(future, 'daily_solve_timer.js')

    def test_anyone_can_open_and_play_a_parked_offer_by_its_share_link(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=8)
        offer.refresh_from_db()
        link = offer.accepted_link
        link.is_deferred = True
        link.save(update_fields=['is_deferred'])
        task = Task.objects.get(task_group=offer.task_group, number='1')

        author = Client()
        author.force_login(self.user)
        page = author.get(offer.play_url())
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'daily_solve_timer.js')
        self.assertNotContains(page, '/ladder/{}/results/'.format(offer.share_hash))

        stranger = Client()
        stranger.force_login(self.other)
        self.assertEqual(stranger.get(offer.play_url()).status_code, 200)
        self.assertEqual(Client().get(offer.play_url()).status_code, 200)
        # The parked number itself stays hidden.
        self.assertEqual(stranger.get('/ladder/{}/'.format(link.number)).status_code, 404)

        ui_url = '/send_raddle_ui/{}/'.format(task.pk)
        payload = {'game_id': LADDER_GAME_ID, 'drafts': json.dumps({'1': 'БЕ'})}
        self.assertEqual(
            stranger.post(ui_url, dict(payload, offer_share=offer.share_hash)).json()['status'],
            'ok',
        )
        self.assertEqual(stranger.post(ui_url, payload).json()['status'], 'not_published')
        self.assertEqual(
            author.post(ui_url, dict(payload, offer_share=offer.share_hash)).json()['status'],
            'ok',
        )

    def test_future_ladder_ui_drafts_require_custom_share_context(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=100)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        client = Client()
        client.force_login(self.other)
        payload = {
            'game_id': LADDER_GAME_ID,
            'drafts': json.dumps({'1': 'БЕС'}),
        }

        blocked = client.post('/send_raddle_ui/{}/'.format(task.pk), payload)
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(blocked.json()['status'], 'not_published')

        allowed = client.post(
            '/send_raddle_ui/{}/'.format(task.pk),
            dict(payload, offer_share=offer.share_hash),
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()['status'], 'ok')

    def test_future_ladder_offline_pack_takes_the_share_token(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=100)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        client = Client()
        client.force_login(self.other)
        url = '/raddle_offline_pack/{}/'.format(task.pk)
        payload = {'game_id': LADDER_GAME_ID}

        self.assertEqual(client.post(url, payload).json()['status'], 'not_published')
        allowed = client.post(url, dict(payload, offer_share=offer.share_hash))
        self.assertEqual(allowed.status_code, 200)
        self.assertIn(allowed.json()['status'], ('ok', 'disabled'))

    def test_served_offline_pack_is_counted(self):
        from django.core.cache import caches

        from games.gameplay import offline_telemetry
        from games.site.views.game import raddle_offline

        caches['offline_play'].clear()
        offer = create_offer(self.user)
        update_offer_content(offer, words=['ЛЕС', 'БЕС'], hints=['л→б'], author='A')
        send_offer(offer)
        accept_offer(offer, at_number=100)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        client = Client()
        client.force_login(self.other)
        with patch.object(raddle_offline, 'resolve_capabilities') as caps:
            caps.return_value.offline_attempts = True
            caps.return_value.offline_timing = False
            response = client.post(
                '/raddle_offline_pack/{}/'.format(task.pk),
                {'game_id': LADDER_GAME_ID, 'offer_share': offer.share_hash},
            )
        self.assertEqual(response.json()['status'], 'ok')
        now = timezone.now()
        self.assertEqual(
            offline_telemetry.totals(now - timedelta(hours=1), now + timedelta(hours=1)).get('pack_served'), 1,
        )

    def test_reset_all_progress_clears_every_actor(self):
        from games.club.offers.ladder import reset_all_raddle_progress

        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Attempt.manager.create(
            task=task, game=self.game, user=self.user, text='РОТ', status='Ok', points=1,
        )
        Attempt.manager.create(
            task=task, game=self.game, user=self.other, text='РОТ', status='Ok', points=1,
        )
        stats = reset_all_raddle_progress(task=task)
        self.assertEqual(stats['attempts'], 2)
        self.assertEqual(Attempt.manager.filter(task=task, game=self.game).count(), 0)

    def _completed_timing(self, task_group, user):
        from games.models import DailySolveTiming, DailyTimingEvent

        DailyTimingEvent.objects.create(
            game=self.game, task_group=task_group, user=user,
            actor_key='user:{}'.format(user.pk), session_id='s', event_id='complete:1', action='complete', seq=1,
        )
        return DailySolveTiming.objects.create(
            game=self.game, task_group=task_group, user=user,
            status=DailySolveTiming.STATUS_COMPLETED, accumulated_ms=0, frozen_ms=0,
        )

    def test_reset_all_progress_clears_timers_so_next_play_is_timed_afresh(self):
        # A completed timer kept after a draft edit froze the author's next
        # preview at 0:00 (offer #115 on production).
        from games.club.offers.ladder import reset_all_raddle_progress
        from games.models import DailySolveTiming, DailyTimingEvent

        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self._completed_timing(offer.task_group, self.user)
        self._completed_timing(offer.task_group, self.other)

        reset_all_raddle_progress(task=task)

        self.assertFalse(DailySolveTiming.objects.filter(task_group=offer.task_group).exists())
        self.assertFalse(DailyTimingEvent.objects.filter(task_group=offer.task_group).exists())

    def test_actor_reset_clears_only_that_actors_timer(self):
        from games.club.offers.ladder import reset_raddle_progress
        from games.models import DailySolveTiming, DailyTimingEvent

        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self._completed_timing(offer.task_group, self.user)
        kept = self._completed_timing(offer.task_group, self.other)

        reset_raddle_progress(task=task, user=self.user)

        self.assertEqual(
            list(DailySolveTiming.objects.filter(task_group=offer.task_group)), [kept],
        )
        self.assertEqual(
            list(DailyTimingEvent.objects.filter(task_group=offer.task_group).values_list('user_id', flat=True)),
            [self.other.pk],
        )

    def test_actor_reset_reconciles_only_that_actor(self):
        from games.club.offers.ladder import reset_raddle_progress

        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        task = Task.objects.get(task_group=offer.task_group, number='1')
        with patch(
            'games.daily.completion.targeted_completion_reconciliation.reconcile_task_group_actors',
        ) as reconcile:
            reset_raddle_progress(task=task, user=self.user)
        kwargs = reconcile.call_args.kwargs
        self.assertEqual(kwargs['actor_keys'], {(None, self.user.pk, None)})
        self.assertFalse(kwargs['include_group_actors'])

    def test_resize_unpublished_offer_resets_progress_for_every_actor(self):
        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['к→р', 'т→д'],
            author='А',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        attempt = Attempt.manager.create(
            task=task,
            game=self.game,
            user=self.other,
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Ok',
            state=json.dumps({'solved_indices': [0, 1, 2]}),
        )
        ChainTaskState.objects.create(
            task=task,
            game=self.game,
            user=self.other,
            game_mode='general',
            state=attempt.state,
            last_attempt=attempt,
        )

        update_offer_content(
            offer,
            words=['ДОМ', 'СОМ', 'СОК', 'МАК'],
            hints=['1', '2', '3'],
            author='А',
            reset_actor_user=self.user,
        )

        self.assertFalse(Attempt.manager.filter(task=task, game=self.game).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=task, game=self.game).exists())

    def test_same_size_offer_edit_resets_other_actor_progress(self):
        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['1', '2'],
            author='А',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Attempt.manager.create(
            task=task,
            game=self.game,
            user=self.other,
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Ok',
        )

        update_offer_content(
            offer,
            words=['ДОМ', 'СОМ', 'СОК'],
            hints=['3', '4'],
            author='А',
            reset_actor_user=self.user,
        )

        self.assertFalse(
            Attempt.manager.filter(task=task, game=self.game, user=self.other).exists()
        )

    def test_resize_published_offer_does_not_reset_progress(self):
        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['1', '2'],
            author='А',
        )
        send_offer(offer)
        offer = accept_offer(offer)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Attempt.manager.create(
            task=task,
            game=self.game,
            user=self.other,
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Ok',
        )

        update_offer_content(
            offer,
            words=['ДОМ', 'СОМ', 'СОК', 'МАК'],
            hints=['3', '4', '5'],
            author='А',
            allow_non_draft=True,
        )

        self.assertEqual(Attempt.manager.filter(task=task, game=self.game).count(), 1)

    def test_support_reset_progress_endpoints(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='A')
        send_offer(offer)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        Attempt.manager.create(
            task=task, game=self.game, user=self.other, text='РОТ', status='Ok', points=1,
        )
        c = Client()
        c.force_login(self.staff)
        resp = c.post(
            reverse('support:ladders_offer_reset', kwargs={'offer_id': offer.pk}),
            content_type='application/json',
            data='{}',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertEqual(resp.json()['reset']['attempts'], 1)

        accept_offer(offer)
        offer.refresh_from_db()
        Attempt.manager.create(
            task=task, game=self.game, user=self.user, text='РОТ', status='Ok', points=1,
        )
        resp2 = c.post(
            reverse(
                'support:ladders_reset_progress',
                kwargs={'link_id': offer.accepted_link_id},
            ),
            content_type='application/json',
            data='{}',
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()['reset']['attempts'], 1)
        self.assertEqual(Attempt.manager.filter(task=task).count(), 0)

    def _sent_offer(self):
        offer = create_offer(self.user)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='Анна')
        with patch('games.ops.telegram.bot.notify.notify_new_ladder_offer'):
            with self.captureOnCommitCallbacks(execute=True):
                send_offer(offer)
        offer.refresh_from_db()
        return offer

    @patch('games.ops.telegram.transport.api.edit_message_reply_markup')
    @patch('games.ops.telegram.transport.api.answer_callback_query')
    def test_offer_is_accepted_from_telegram_button(self, answer_mock, edit_mock):
        from games.ops.telegram.bot.callbacks import handle_callback_query
        from games.ops.telegram.bot.notify import _offer_keyboard

        offer = self._sent_offer()
        button = _offer_keyboard('ladder', offer)['inline_keyboard'][0][0]
        self.assertEqual(button['text'], '✅ Принять')
        with self.captureOnCommitCallbacks(execute=True):
            handle_callback_query({
                'id': 'cb', 'data': button['callback_data'],
                'message': {'chat': {'id': 12345}, 'message_id': 5},
            })
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ACCEPTED)
        label = edit_mock.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['text']
        self.assertEqual(label, '✅ Принята №{}'.format(offer.accepted_link.number))

        # A second tap is refused with the service's own message, nothing changes.
        handle_callback_query({
            'id': 'cb2', 'data': button['callback_data'],
            'message': {'chat': {'id': 12345}, 'message_id': 5},
        })
        self.assertTrue(answer_mock.call_args.kwargs.get('show_alert'))

    @override_settings(TELEGRAM_ADMIN_CHAT_ID='12345', TELEGRAM_BOT_TOKEN='t', TELEGRAM_WEBHOOK_SECRET='secret')
    @patch('games.ops.telegram.transport.api.send_message')
    @patch('games.ops.telegram.transport.api.answer_callback_query')
    def test_offer_goes_back_for_revision_with_the_replied_note(self, _answer_mock, send_mock):
        from games.ops.telegram.bot.callbacks import handle_callback_query
        from games.ops.telegram.bot.notify import _offer_keyboard

        offer = self._sent_offer()
        button = _offer_keyboard('ladder', offer)['inline_keyboard'][0][1]
        self.assertEqual(button['text'], '↩️ На доработку')
        handle_callback_query({
            'id': 'cb', 'data': button['callback_data'],
            'message': {'chat': {'id': 12345}, 'message_id': 5},
        })
        prompt = send_mock.call_args.args[1]
        self.assertTrue(prompt.startswith('↩️ На доработку: лесенка #{}'.format(offer.pk)))
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_SENT)  # nothing until the note arrives

        with patch('games.ops.telegram.bot.replies.send_message'), \
                patch('games.ops.telegram.bot.offers.logger'), \
                patch('games.ops.telegram.transport.api.send_message') as confirm_mock:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post('/telegram/webhook/secret/', data={'message': {
                    'message_id': 9,
                    'chat': {'id': 12345, 'type': 'group'},
                    'from': {'id': 1},
                    'text': 'Подсказка к→р слишком прямая',
                    'reply_to_message': {'from': {'is_bot': True}, 'text': prompt},
                }}, content_type='application/json')
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        self.assertEqual(offer.admin_note, 'Подсказка к→р слишком прямая')
        self.assertIn('возвращено автору', confirm_mock.call_args.args[1])

    def test_send_offer_notifies_admin(self):
        from unittest.mock import patch

        offer = create_offer(self.user)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ'],
            hints=['к→р'],
            author='Анна',
            comment='Проверьте пожалуйста',
        )
        with patch('games.ops.telegram.bot.notify.notify_new_ladder_offer') as mock_notify:
            with self.captureOnCommitCallbacks(execute=True):
                send_offer(offer)
            mock_notify.assert_called_once_with(offer.pk)

        from games.ops.telegram.bot.notify import format_ladder_offer_message

        offer.refresh_from_db()
        text = format_ladder_offer_message(offer)
        self.assertIn('Новая лесенка на проверку', text)
        self.assertIn('/support/actor/user/{}/'.format(self.user.pk), text)
        self.assertIn('к→р → <tg-spoiler>РОТ</tg-spoiler>', text)
        self.assertIn('Старт: <tg-spoiler>КОТ</tg-spoiler>', text)
        self.assertIn('Проверьте пожалуйста', text)
        self.assertIn('/support/ladders/', text)
