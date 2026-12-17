"""Tests for user salad offers (/create_salad, share hash, accept)."""

import json
import re
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import reverse

from games.club.offers.salad import (
    accept_offer,
    convert_accepted_idea,
    create_offer,
    request_revision,
    send_offer,
    serialize_offer,
    update_offer_content,
)
from games.console.games.salad import ensure_word_salad_game
from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.daily.catalog.word_salad import WORD_SALAD_PUBLISH_START_TAG
from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    GameTaskGroup,
    HTMLPage,
    Profile,
    Project,
    Task,
    Team,
    WordSaladOffer,
)
from games.ops.analytics.identity import ANON_COOKIE_NAME
from games.puzzles.salad.rules import (
    WORD_SALAD_GAME_ID,
    parse_task_payload,
    validate_puzzle,
)

VALID_GRID = 'B C D E\nI H G F\nJ K L M\nQ P O N'
VALID_WORDS = 'BCDEFGHIJKLMNOPQ'


def _ensure_reference_rows():
    Project.objects.get_or_create(pk='main', defaults={})
    Project.objects.get_or_create(pk='sections', defaults={})
    CheckerType.objects.get_or_create(pk='word_salad')
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})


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


def _make_ready_user(username):
    user = User.objects.create_user(username, password='x')
    Profile.objects.create(
        user=user,
        first_name='Анна',
        last_name='Автор',
        telegram_handle=username.replace('-', '_')[:32],
        telegram_verified=True,
    )
    return user


class WordSaladOfferFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        _ensure_social_apps()
        cls.game = ensure_word_salad_game()
        tags = dict(cls.game.tags or {})
        tags[WORD_SALAD_PUBLISH_START_TAG] = '2099-01-01T00:00:00+03:00'
        cls.game.tags = tags
        cls.game.save(update_fields=['tags'])
        cls.user = _make_ready_user('salad-author')
        cls.other = _make_ready_user('salad-other')
        cls.staff = User.objects.create_user('salad-staff', password='x', is_staff=True)
        Profile.objects.create(
            user=cls.staff, first_name='S', last_name='T',
            telegram_handle='salad_staff', telegram_verified=True,
        )
        Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)[0].user_set.add(cls.staff)

    def test_profile_gate_blocks_without_telegram(self):
        self.user.profile.telegram_handle = ''
        self.user.profile.save(update_fields=['telegram_handle'])
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_salad/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['profile_ready'])

    def test_create_page_has_three_actions(self):
        c = Client()
        c.force_login(self.user)
        resp = c.get('/create_salad/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Предложить идею')
        self.assertContains(resp, 'Предложить готовый Салатик')
        self.assertContains(resp, 'Конструктор Салатиков')
        self.assertContains(resp, 'https://vikhrovvs.github.io/word-grid/')
        self.assertContains(resp, 'Предложить опубликовать')
        self.assertNotContains(resp, 'Отправить Андрею')
        self.assertContains(resp, 'word_salad_grid_editor.js')
        self.assertContains(resp, 'offer_draft_autosave.js')
        self.assertContains(resp, 'Находки вне зачёта')

    def test_save_without_near_answers_field_keeps_them(self):
        # A page from before near-answers existed passes None: keep the list.
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        content = {
            'theme': 'Тестовый салатик',
            'grid_text': VALID_GRID,
            'words_text': 'BCDE\nFGHI\nJKLM\nNOPQ',
        }
        update_offer_content(offer, near_words_text='BCD', **content)
        update_offer_content(offer, near_words_text=None, **content)
        offer.refresh_from_db()
        self.assertEqual(offer.near_words_text, 'BCD')
        update_offer_content(offer, near_words_text='', **content)
        offer.refresh_from_db()
        self.assertEqual(offer.near_words_text, '')

    def test_words_unordered_flag_is_kept_on_the_task(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        content = {
            'theme': 'Тестовый салатик',
            'grid_text': VALID_GRID,
            'words_text': 'BCDE\nFGHI\nJKLM\nNOPQ',
        }
        self.assertFalse(serialize_offer(offer).words_unordered)
        update_offer_content(offer, words_unordered=True, **content)
        self.assertTrue(serialize_offer(offer).words_unordered)
        update_offer_content(offer, **content)
        self.assertTrue(serialize_offer(offer).words_unordered)
        update_offer_content(offer, words_unordered=False, **content)
        self.assertFalse(serialize_offer(offer).words_unordered)

    def test_custom_salad_can_accept_a_word_path(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Тестовый салатик',
            grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        client = Client()
        client.force_login(self.user)
        page = client.get(offer.play_url())
        self.assertEqual(page.status_code, 200)
        html = page.content.decode('utf-8')
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(
            r'name="gameplay_context" value="([^"]+)"', html,
        ).group(1)
        response = client.post(
            '/send_attempt/{}/'.format(task_id),
            {
                'gameplay_context': context,
                'variable': task_id,
                'game_id': 'salad',
                'action': 'solve',
                'path': json.dumps([0, 1, 2, 3]),
                'correct_only': '1',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['word_salad_correct'], response.json())

    def test_reset_offer_clears_personal_and_team_progress(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer, theme='Тестовый салатик', grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        old_revision = task.attempt_revision
        team = Team.objects.create(name='salad-reset-team')
        Attempt.manager.create(
            task=task, game=self.game, user=self.user, text='{}', status='Ok', points=1,
        )
        Attempt.manager.create(
            task=task, game=self.game, team=team, text='{}', status='Ok', points=1,
        )
        ChainTaskState.objects.create(
            task=task, game=self.game, user=self.user, game_mode='general', state='{}',
        )
        ChainTaskState.objects.create(
            task=task, game=self.game, team=team, game_mode='general', state='{}',
        )

        client = Client()
        client.force_login(self.user)
        self.user.profile.team_on = team
        self.user.profile.save(update_fields=['team_on'])
        response = client.post(
            reverse('ui_create_salad_reset', kwargs={'offer_id': offer.pk}),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['deleted_attempts'], 2)
        task.refresh_from_db()
        self.assertEqual(task.attempt_revision, old_revision)
        self.assertFalse(Attempt.manager.filter(task=task).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=task).exists())

        page = client.get(offer.play_url(), HTTP_X_INTEROVES_PLAY_MODE='personal')
        html = page.content.decode('utf-8')
        context = re.search(r'name="gameplay_context" value="([^"]+)"', html).group(1)
        retry = client.post(
            '/send_attempt/{}/'.format(task.pk),
            {
                'gameplay_context': context,
                'variable': task.pk,
                'game_id': 'salad',
                'action': 'solve',
                'path': json.dumps([0, 1, 2, 3]),
                'correct_only': '1',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            HTTP_X_INTEROVES_PLAY_MODE='personal',
        )
        self.assertTrue(retry.json()['word_salad_correct'], retry.json())

    def test_reset_offer_clears_requester_progress_not_author(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer, theme='Тестовый салатик', grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        for player in (self.user, self.staff, self.other):
            Attempt.manager.create(
                task=task, game=self.game, user=player, text='{}', status='Ok', points=1,
            )
            ChainTaskState.objects.create(
                task=task, game=self.game, user=player, game_mode='general', state='{}',
            )

        for player in (self.staff, self.other):
            client = Client()
            client.force_login(player)
            response = client.post(
                reverse('ui_create_salad_reset', kwargs={'offer_id': offer.pk}),
            )
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()['deleted_attempts'], 1)
            self.assertFalse(Attempt.manager.filter(task=task, user=player).exists())
            self.assertFalse(ChainTaskState.objects.filter(task=task, user=player).exists())

        self.assertTrue(Attempt.manager.filter(task=task, user=self.user).exists())
        self.assertTrue(ChainTaskState.objects.filter(task=task, user=self.user).exists())

    def test_draft_page_offers_reset_instead_of_missing_replay(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer, theme='Тестовый салатик', grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        client = Client()
        client.force_login(self.other)
        html = client.get(offer.play_url()).content.decode('utf-8')
        self.assertIn('Полностью сбросить решение', html)
        self.assertNotIn('/replay/', html)
        self.assertNotIn('сохранилось между окнами', html)
        # A draft is timed by its share hash, like a published Салатик.
        self.assertIn('/salad/{}/timing/'.format(offer.share_hash), html)

        anon_html = Client().get(offer.play_url()).content.decode('utf-8')
        self.assertIn('Полностью сбросить решение', anon_html)
        self.assertNotIn('/replay/', anon_html)
        self.assertIn('Войдите, чтобы решение сохранилось между окнами.', anon_html)
        self.assertIn('/accounts/login/?next=', anon_html)

    def test_anonymous_player_resets_own_draft_run(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer, theme='Тестовый салатик', grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        task = Task.objects.get(task_group=offer.task_group, number='1')
        client = Client()
        client.get(offer.play_url())
        anon_key = client.cookies[ANON_COOKIE_NAME].value
        self.assertTrue(anon_key)
        Attempt.manager.create(
            task=task, game=self.game, anon_key=anon_key, text='{}', status='Ok', points=1,
        )
        Attempt.manager.create(
            task=task, game=self.game, anon_key='someone-else', text='{}', status='Ok', points=1,
        )
        response = client.post(
            reverse('ui_create_salad_reset', kwargs={'offer_id': offer.pk}),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['deleted_attempts'], 1)
        self.assertFalse(Attempt.manager.filter(task=task, anon_key=anon_key).exists())
        self.assertTrue(Attempt.manager.filter(task=task, anon_key='someone-else').exists())

        send_offer(offer)
        accept_offer(offer)
        response = client.post(
            reverse('ui_create_salad_reset', kwargs={'offer_id': offer.pk}),
        )
        self.assertEqual(response.status_code, 403)

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_accepted_future_salad_accepts_attempts_from_share_link(self, _send_admin_message):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Типы музыкальных коллективов',
            grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        send_offer(offer)
        accept_offer(offer)
        offer.refresh_from_db()
        self.assertIsNotNone(offer.accepted_link_id)
        self.assertEqual(
            list(offer.task_group.authors.values_list('user_id', flat=True)),
            [self.user.pk],
        )
        client = Client()
        client.force_login(self.other)
        page = client.get(offer.play_url())
        self.assertEqual(page.status_code, 200)
        canonical_page = client.get('/games/salad/{}/'.format(offer.share_hash), follow=True)
        self.assertEqual(canonical_page.status_code, 200)
        self.assertContains(canonical_page, 'name="offer_share" value="{}"'.format(offer.share_hash))
        html = page.content.decode('utf-8')
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(
            r'name="gameplay_context" value="([^"]+)"', html,
        ).group(1)
        payload = {
            'gameplay_context': context,
            'variable': task_id,
            'game_id': 'salad',
            'action': 'solve',
            'path': json.dumps([0, 1, 2, 3]),
            'correct_only': '1',
        }
        self.assertContains(page, 'name="offer_share" value="{}"'.format(offer.share_hash))
        blocked = client.post(
            '/send_attempt/{}/'.format(task_id),
            payload,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(blocked.json()['status'], 'not_published')
        self.assertFalse(Attempt.manager.filter(task_id=task_id).exists())

        forged = dict(payload, offer_share='a' * 16)
        still_blocked = client.post(
            '/send_attempt/{}/'.format(task_id),
            forged,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(still_blocked.json()['status'], 'not_published')

        allowed = client.post(
            '/send_attempt/{}/'.format(task_id),
            dict(payload, offer_share=offer.share_hash),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertTrue(allowed.json()['word_salad_correct'], allowed.json())

    def test_parked_salad_stays_open_by_its_share_link(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Типы музыкальных коллективов',
            grid_text=VALID_GRID,
            words_text='BCDE\nFGHI\nJKLM\nNOPQ',
        )
        send_offer(offer)
        accept_offer(offer)
        offer.refresh_from_db()
        link = offer.accepted_link
        link.is_deferred = True
        link.save(update_fields=['is_deferred'])

        anon_page = Client().get(offer.play_url())
        self.assertEqual(anon_page.status_code, 200)
        # The parked number is not public: no title, card or share link names it.
        self.assertNotContains(anon_page, '№{}'.format(link.number))
        self.assertContains(anon_page, 'Типы музыкальных коллективов')
        self.assertEqual(Client().get('/salad/{}/'.format(link.number)).status_code, 404)

        client = Client()
        client.force_login(self.other)
        html = client.get(offer.play_url()).content.decode('utf-8')
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(r'name="gameplay_context" value="([^"]+)"', html).group(1)
        payload = {
            'gameplay_context': context,
            'variable': task_id,
            'game_id': 'salad',
            'action': 'solve',
            'path': json.dumps([0, 1, 2, 3]),
            'correct_only': '1',
        }
        blocked = client.post(
            '/send_attempt/{}/'.format(task_id), payload,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(blocked.json()['status'], 'not_published')
        allowed = client.post(
            '/send_attempt/{}/'.format(task_id),
            dict(payload, offer_share=offer.share_hash),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertTrue(allowed.json()['word_salad_correct'], allowed.json())
        card = ''.join((allowed.json().get('update_task_html_new') or {}).values())
        self.assertIn('data-task-id', card)
        self.assertNotIn('№{}'.format(link.number), card)
        self.assertNotIn('/salad/{}/'.format(link.number), card)
        # The result-share card links the share hash, not the parked number.
        from games.site.views.game.render import _task_card_public_identity
        self.assertEqual(
            _task_card_public_identity(link.game, offer.task_group, link),
            (offer.share_hash, 'Типы музыкальных коллективов'),
        )

    def test_schedule_created_salad_has_hash_page_and_staff_number(self):
        from games.console.games.salad import create_word_salad

        detail = create_word_salad()
        link = GameTaskGroup.objects.get(pk=detail['link_id'])
        self.assertTrue(link.share_hash)
        self.assertIn('/salad/{}/'.format(link.share_hash), detail['site_url'])
        task = Task.objects.get(task_group_id=link.task_group_id, number='1')
        from games.puzzles.salad.rules import serialize_task_data
        task.checker_data = serialize_task_data(VALID_GRID, 'BCDE\nFGHI\nJKLM\nNOPQ')
        task.save(update_fields=['checker_data'])

        visitor = Client()
        visitor.force_login(self.other)
        self.assertEqual(visitor.get('/salad/{}/'.format(link.number)).status_code, 404)
        page = visitor.get(detail['site_url'])
        self.assertEqual(page.status_code, 200)
        html = page.content.decode('utf-8')
        task_id = re.search(r'data-task-id="(\d+)"', html).group(1)
        context = re.search(r'name="gameplay_context" value="([^"]+)"', html).group(1)
        blocked = visitor.post(
            '/send_attempt/{}/'.format(task_id),
            {
                'gameplay_context': context,
                'variable': task_id,
                'game_id': 'salad',
                'action': 'solve',
                'path': json.dumps([0, 1, 2, 3]),
                'correct_only': '1',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(blocked.json()['status'], 'not_published')
        opened = visitor.post(
            '/send_attempt/{}/'.format(task_id),
            {
                'gameplay_context': context,
                'variable': task_id,
                'game_id': 'salad',
                'action': 'solve',
                'path': json.dumps([0, 1, 2, 3]),
                'correct_only': '1',
                'offer_share': link.share_hash,
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(opened.json()['status'], 'ok')

        staff = Client()
        staff.force_login(self.staff)
        self.assertEqual(staff.get('/salad/{}/'.format(link.number)).status_code, 200)

    def test_idea_create_send_accept_without_task_or_schedule(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        self.assertIsNone(offer.task_group_id)
        self.assertEqual(offer.author, 'Анна Автор')
        self.assertEqual(offer.play_url(), '')
        update_offer_content(
            offer,
            theme='Города',
            idea_text='Столицы Европы, можно редкие',
            suggested_words='ОСЛО\nРИМ',
            comment='если влезет',
        )
        send_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_SENT)
        accept_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_ACCEPTED)
        self.assertIsNone(offer.accepted_link_id)
        self.assertFalse(GameTaskGroup.objects.filter(game_id=WORD_SALAD_GAME_ID).exists())

    def test_accepted_idea_can_be_converted_to_editable_grid_draft(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        update_offer_content(offer, theme='Города', idea_text='Столицы Европы', suggested_words='РИМ')
        send_offer(offer)
        accept_offer(offer)

        draft = convert_accepted_idea(offer)
        self.assertEqual(draft.kind, WordSaladOffer.KIND_FULL)
        self.assertEqual(draft.status, WordSaladOffer.STATUS_DRAFT)
        self.assertEqual(draft.converted_from_id, offer.pk)
        self.assertEqual(draft.theme, 'Города')
        self.assertEqual(draft.idea_text, 'Столицы Европы')
        self.assertTrue(draft.task_group_id)
        self.assertEqual(convert_accepted_idea(offer).pk, draft.pk)

    def test_create_page_has_accepted_ideas_tab_and_convert_endpoint(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        update_offer_content(offer, theme='Города', idea_text='Столицы Европы')
        send_offer(offer)
        accept_offer(offer)
        c = Client()
        c.force_login(self.user)
        page = c.get('/create_salad/')
        self.assertContains(page, 'Принятые идеи')
        response = c.post('/create_salad/{}/convert/'.format(offer.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['offer']['kind'], WordSaladOffer.KIND_FULL)

    def test_idea_send_requires_theme_and_text(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        with self.assertRaisesRegex(Exception, 'тему'):
            send_offer(offer)
        update_offer_content(offer, theme='Тема')
        with self.assertRaisesRegex(Exception, 'идею'):
            send_offer(offer)

    def test_full_create_send_accept_keeps_task(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        update_offer_content(
            offer,
            theme='Алфавитная дорожка',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
            rare_words_text='BCDE',
            comment='готово',
        )
        Attempt.manager.create(
            task=task,
            game=self.game,
            user=self.other,
            text=json.dumps({'path': [0, 1, 2, 3]}),
            status='Wrong',
        )
        send_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_SENT)
        accept_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_ACCEPTED)
        self.assertIsNotNone(offer.accepted_link_id)
        self.assertEqual(offer.accepted_link.task_group_id, offer.task_group_id)
        self.assertEqual(Task.objects.filter(task_group=offer.task_group).count(), 1)
        self.assertEqual(Attempt.manager.filter(task=task, game=self.game).count(), 1)
        task.refresh_from_db()
        grid, words, rare_words = parse_task_payload(task.checker_data, '')
        validate_puzzle(grid, words)
        self.assertEqual(rare_words, ['BCDE'])
        task.refresh_from_db()
        self.assertEqual(task.tags.get('author'), 'Анна Автор')
        self.assertEqual(offer.author, 'Анна Автор')
        from games.console.games.salad import get_word_salad_detail, list_word_salad_rows
        row = next(item for item in list_word_salad_rows() if item.link_id == offer.accepted_link_id)
        self.assertEqual(row.site_url, offer.play_url())
        self.assertEqual(get_word_salad_detail(offer.accepted_link_id)['site_url'], offer.play_url())
        self.assertNotEqual(row.site_url, row.preview_url)
        from games.ops.telegram.links import task_play_url
        self.assertIn(offer.share_hash, task_play_url(self.game, task))

    def test_full_send_rejects_placeholder_and_removable_letter(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        with self.assertRaisesRegex(Exception, 'заглушку|Соберите'):
            send_offer(offer)
        update_offer_content(
            offer,
            theme='короткое',
            grid_text='A B C D\nH G F E\nI J K L\nP O N M',
            words_text='ABCD',
        )
        with self.assertRaisesRegex(Exception, 'можно убрать'):
            send_offer(offer)

    def test_incomplete_draft_does_not_send_stale_puzzle(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
            rare_words_text='BCDE',
        )
        update_offer_content(
            offer,
            theme='Города',
            grid_text='B C D',
            words_text=VALID_WORDS,
        )
        offer.refresh_from_db()
        row = serialize_offer(offer)
        self.assertIn('B', row.grid_text)
        self.assertNotIn('Q P O N', row.grid_text)
        self.assertFalse(row.is_playable)
        with self.assertRaisesRegex(Exception, '16'):
            send_offer(offer)

    def test_hash_page_public_after_grid_saved(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
        )
        c = Client()
        resp = c.get('/salad/{}/'.format(offer.share_hash))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'new-word-salad__cell')

    def test_author_cannot_edit_after_send(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
        )
        send_offer(offer)
        c = Client()
        c.force_login(self.user)
        resp = c.post(
            '/create_salad/{}/'.format(offer.pk),
            data=json.dumps({'theme': 'другое', 'grid_text': VALID_GRID, 'words_text': VALID_WORDS}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

    def test_http_create_idea_and_full(self):
        c = Client()
        c.force_login(self.user)
        idea = c.post(
            '/create_salad/create/',
            data=json.dumps({'kind': 'idea'}),
            content_type='application/json',
        )
        self.assertEqual(idea.status_code, 200)
        self.assertEqual(idea.json()['offer']['kind'], 'idea')
        self.assertFalse(idea.json()['offer']['is_playable'])
        full = c.post(
            '/create_salad/create/',
            data=json.dumps({'kind': 'full'}),
            content_type='application/json',
        )
        self.assertEqual(full.status_code, 200)
        self.assertEqual(full.json()['offer']['kind'], 'full')

    def test_http_create_rejects_malformed_and_non_object_json(self):
        client = Client()
        client.force_login(self.user)
        initial_count = WordSaladOffer.objects.filter(user=self.user).count()

        for payload in ('{', '[]'):
            with self.subTest(payload=payload):
                response = client.post(
                    '/create_salad/create/',
                    data=payload,
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    WordSaladOffer.objects.filter(user=self.user).count(),
                    initial_count,
                )

    def test_support_accepts_sent_full_offer(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
        )
        send_offer(offer)
        c = Client()
        c.force_login(self.staff)
        resp = c.post(reverse('support:word_salad_offer_accept', args=[offer.pk]))
        self.assertEqual(resp.status_code, 200)
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_ACCEPTED)
        self.assertTrue(GameTaskGroup.objects.filter(pk=offer.accepted_link_id).exists())

    def test_support_dashboard_has_sent_tab(self):
        c = Client()
        c.force_login(self.staff)
        resp = c.get(reverse('support:word_salad'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-tab="sent"')
        self.assertContains(resp, 'id="dc-offers"')
        self.assertContains(resp, 'word_salad_grid_editor.js')
        self.assertContains(resp, 'dc-edit-author')
        self.assertContains(resp, 'dc-offer-author')

    def test_revision_returns_to_draft(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        update_offer_content(offer, theme='Тема', idea_text='текст')
        send_offer(offer)
        request_revision(offer, admin_note='добавьте ещё образов')
        offer.refresh_from_db()
        self.assertEqual(offer.status, WordSaladOffer.STATUS_DRAFT)
        self.assertEqual(offer.admin_note, 'добавьте ещё образов')

    def test_resolve_game_for_draft_salad(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        game = GameTaskGroup.resolve_game_for_task(task)
        self.assertIsNotNone(game)
        self.assertEqual(game.id, WORD_SALAD_GAME_ID)
        game_hinted = GameTaskGroup.resolve_game_for_task(task, game_id=WORD_SALAD_GAME_ID)
        self.assertEqual(game_hinted.id, WORD_SALAD_GAME_ID)

    def test_merge_preview_counts_salad_offers(self):
        from games.identity.merge.account import build_account_merge_preview

        create_offer(self.user, kind=WordSaladOffer.KIND_IDEA)
        preview = build_account_merge_preview(self.other, self.user)
        self.assertEqual(preview['offers'], 1)

    def test_create_offer_fills_author_from_profile(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self.assertEqual(offer.author, 'Анна Автор')
        self.assertEqual(task.tags.get('author'), 'Анна Автор')
        row = serialize_offer(offer)
        self.assertEqual(row.author, 'Анна Автор')

    def test_update_offer_author_syncs_task_tags(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
            author='Псевдоним',
        )
        offer.refresh_from_db()
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self.assertEqual(offer.author, 'Псевдоним')
        self.assertEqual(task.tags.get('author'), 'Псевдоним')
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
        )
        offer.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(offer.author, 'Псевдоним')
        self.assertEqual(task.tags.get('author'), 'Псевдоним')

    def test_accept_copies_offer_author_to_task(self):
        offer = create_offer(self.user, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            offer,
            theme='Города',
            grid_text=VALID_GRID,
            words_text=VALID_WORDS,
            author='Гость',
            allow_non_draft=True,
        )
        send_offer(offer)
        accept_offer(offer)
        task = Task.objects.get(task_group=offer.task_group, number='1')
        self.assertEqual(task.tags.get('author'), 'Гость')
