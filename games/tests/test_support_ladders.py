import json
from datetime import datetime
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import reverse

from games.console.games import ladder as ladder_svc
from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.daily.catalog.ladder import LADDER_GAME_ID, LADDER_PUBLISH_START_TAG
from games.models import (
    Attempt,
    CheckerType,
    Game,
    GameTaskGroup,
    HTMLPage,
    LadderOffer,
    Profile,
    Project,
    Task,
)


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
        },
    )
    tags = dict(game.tags or {})
    tags[LADDER_PUBLISH_START_TAG] = '2026-07-08T00:00:00+03:00'
    game.tags = tags
    game.project = project
    game.save(update_fields=['tags', 'project'])
    return game


class LadderSupportServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.game = _make_ladder_game()

    def setUp(self):
        # Все создаваемые лесенки по умолчанию ещё не вышли — свободная перестановка.
        ladder_svc.set_publish_start('2099-01-01')

    def test_create_insert_shifts_numbers_and_dates(self):
        a = ladder_svc.create_ladder(
            at_number=1,
            words=['КОТ', 'РОТ'],
            hints=['первая буква'],
        )
        b = ladder_svc.create_ladder(
            at_number=2,
            words=['ДОМ', 'СОМ'],
            hints=['первая буква'],
        )
        self.assertEqual(a['number'], 1)
        self.assertEqual(b['number'], 2)

        inserted = ladder_svc.create_ladder(
            at_number=2,
            words=['ЛЕС', 'БЕС'],
            hints=['первая буква'],
        )
        self.assertEqual(inserted['number'], 2)

        rows = ladder_svc.list_ladder_rows()
        nums = [r.number for r in rows]
        self.assertEqual(nums, [1, 2, 3])
        # original #2 became #3
        self.assertEqual(rows[0].words_preview, 'КОТ → РОТ')
        self.assertEqual(rows[1].words_preview, 'ЛЕС → БЕС')
        self.assertEqual(rows[2].words_preview, 'ДОМ → СОМ')
        self.assertEqual(rows[0].publish_date, '2099-01-01')
        self.assertEqual(rows[1].publish_date, '2099-01-02')
        self.assertEqual(rows[2].publish_date, '2099-01-03')
        # internal ids of old ladders unchanged
        self.assertEqual(rows[0].link_id, a['link_id'])
        self.assertEqual(rows[2].link_id, b['link_id'])

    def test_reorder_updates_public_numbers_keeps_ids(self):
        first = ladder_svc.create_ladder(
            at_number=1, words=['ААА', 'БББ'], hints=['x']
        )
        second = ladder_svc.create_ladder(
            at_number=2, words=['ВВВ', 'ГГГ'], hints=['y']
        )
        third = ladder_svc.create_ladder(
            at_number=3, words=['ДДД', 'ЕЕЕ'], hints=['z']
        )
        rows = ladder_svc.reorder_ladders([
            third['link_id'],
            first['link_id'],
            second['link_id'],
        ])
        self.assertEqual([r.link_id for r in rows], [
            third['link_id'], first['link_id'], second['link_id'],
        ])
        self.assertEqual([r.number for r in rows], [1, 2, 3])
        link = GameTaskGroup.objects.get(pk=third['link_id'])
        self.assertEqual(link.number, '1')
        self.assertEqual(link.name, 'Лесенка #1')

    def test_cannot_reorder_published(self):
        ladder_svc.set_publish_start('2026-07-08')
        a = ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        b = ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        c = ladder_svc.create_ladder(at_number=3, words=['Д', 'Е'], hints=['z'])
        d = ladder_svc.create_ladder(at_number=4, words=['Ж', 'З'], hints=['w'])
        now = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        # №1 и №2 вышли; нельзя поставить вышедшую на место будущей
        with self.assertRaises(ladder_svc.LadderSupportError):
            ladder_svc.reorder_ladders(
                [c['link_id'], a['link_id'], b['link_id'], d['link_id']],
                now=now,
            )
        # нельзя поменять местами две вышедшие
        with self.assertRaises(ladder_svc.LadderSupportError):
            ladder_svc.reorder_ladders(
                [b['link_id'], a['link_id'], c['link_id'], d['link_id']],
                now=now,
            )
        # будущие между собой — ок, префикс вышедших на месте
        rows = ladder_svc.reorder_ladders(
            [a['link_id'], b['link_id'], d['link_id'], c['link_id']],
            now=now,
        )
        self.assertEqual(
            [r.link_id for r in rows],
            [a['link_id'], b['link_id'], d['link_id'], c['link_id']],
        )
        self.assertEqual([r.number for r in rows], [1, 2, 3, 4])
        self.assertEqual(GameTaskGroup.objects.get(pk=d['link_id']).number, '3')
        self.assertEqual(GameTaskGroup.objects.get(pk=c['link_id']).number, '4')

    def test_cannot_insert_among_published(self):
        ladder_svc.set_publish_start('2026-07-08')
        ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        ladder_svc.create_ladder(at_number=3, words=['Д', 'Е'], hints=['z'])
        now = datetime(2026, 7, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with self.assertRaises(ladder_svc.LadderSupportError):
            ladder_svc.create_ladder(
                at_number=1, words=['Л', 'М'], hints=['h'], now=now,
            )
        with self.assertRaises(ladder_svc.LadderSupportError):
            ladder_svc.create_ladder(
                at_number=2, words=['Л', 'М'], hints=['h'], now=now,
            )
        created = ladder_svc.create_ladder(
            at_number=3, words=['Л', 'М'], hints=['h'], now=now,
        )
        self.assertEqual(created['number'], 3)
        rows = ladder_svc.list_ladder_rows(now=now)
        self.assertEqual([r.number for r in rows], [1, 2, 3, 4])

    def test_update_content(self):
        created = ladder_svc.create_ladder(
            at_number=1, words=['СТАРТ', 'ФИНИШ'], hints=['заглушка']
        )
        detail = ladder_svc.update_ladder(
            created['link_id'],
            words=['МОРЕ', 'ГОРЕ'],
            hints=['первая буква'],
            intro='гостевая',
            author='Тест',
            title='Море горя',
        )
        self.assertEqual(detail['words'], ['МОРЕ', 'ГОРЕ'])
        self.assertEqual(detail['author'], 'Тест')
        self.assertEqual(detail['title'], 'Море горя')
        self.assertEqual(detail['intro'], 'гостевая')
        self.assertFalse(detail['mixed_script'])
        task = Task.objects.get(pk=detail['task_id'])
        self.assertEqual(task.tags.get('author'), 'Тест')
        self.assertEqual(task.tags.get('title'), 'Море горя')

    def test_detail_has_clue_votes(self):
        from games.models import RaddleClueLike

        created = ladder_svc.create_ladder(
            at_number=1, words=['МОРЕ', 'ГОРЕ', 'ГОРА'], hints=['первая буква', 'последняя буква'],
        )
        task = Task.objects.get(pk=created['task_id'])
        RaddleClueLike.objects.create(task=task, hint_index=0, anon_key='a', value=1, clue_text='первая буква')
        RaddleClueLike.objects.create(task=task, hint_index=0, anon_key='b', value=-1, clue_text='старый текст')
        RaddleClueLike.objects.create(task=task, hint_index=1, anon_key='a', value=-1, clue_text='последняя буква')

        detail = ladder_svc.get_ladder_detail(created['link_id'])

        self.assertEqual(detail['hint_votes'], [
            {'likes': 1, 'dislikes': 1, 'old_likes': 0, 'old_dislikes': 1},
            {'likes': 0, 'dislikes': 1, 'old_likes': 0, 'old_dislikes': 0},
        ])

    def test_resize_future_ladder_resets_preview_progress(self):
        created = ladder_svc.create_ladder(
            at_number=1,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['1', '2'],
        )
        task = Task.objects.get(pk=created['task_id'])
        Attempt.manager.create(
            task=task,
            game=self.game,
            anon_key='preview-friend',
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Ok',
        )

        ladder_svc.update_ladder(
            created['link_id'],
            words=['ДОМ', 'СОМ', 'СОК', 'МАК'],
            hints=['3', '4', '5'],
        )

        self.assertFalse(Attempt.manager.filter(task=task, game=self.game).exists())

    def test_resize_published_ladder_does_not_reset_progress(self):
        self.game.tags = {
            **(self.game.tags or {}),
            LADDER_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])
        created = ladder_svc.create_ladder(
            at_number=1,
            words=['КОТ', 'РОТ', 'РОД'],
            hints=['1', '2'],
        )
        task = Task.objects.get(pk=created['task_id'])
        Attempt.manager.create(
            task=task,
            game=self.game,
            anon_key='published-player',
            text=json.dumps({'word_index': 1, 'word': 'РОТ'}),
            status='Ok',
        )

        ladder_svc.update_ladder(
            created['link_id'],
            words=['ДОМ', 'СОМ', 'СОК', 'МАК'],
            hints=['3', '4', '5'],
        )

        self.assertEqual(Attempt.manager.filter(task=task, game=self.game).count(), 1)

    def test_create_uses_new_placeholders(self):
        created = ladder_svc.create_ladder(at_number=1)
        self.assertEqual(created['words'], ['ОДИН', 'ДВА'])

    def test_intro_does_not_default_to_ladder_title(self):
        created = ladder_svc.create_ladder(
            at_number=1, words=['ААА', 'БББ'], hints=['x']
        )
        self.assertEqual(created['intro'], '')
        task = Task.objects.get(pk=created['task_id'])
        self.assertEqual(task.text, '')
        # Нельзя «сохранить» публичный заголовок в intro.
        detail = ladder_svc.update_ladder(
            created['link_id'],
            words=['ААА', 'БББ'],
            hints=['x'],
            intro='Лесенка #1',
        )
        self.assertEqual(detail['intro'], '')
        # Старый мусор в text сбрасывается при перенумерации.
        task.text = 'Лесенка #1'
        task.save(update_fields=['text'])
        second = ladder_svc.create_ladder(
            at_number=1, words=['ВВВ', 'ГГГ'], hints=['y']
        )
        task.refresh_from_db()
        self.assertEqual(task.text, '')
        self.assertEqual(second['number'], 1)
        self.assertEqual(Task.objects.get(pk=created['task_id']).text, '')

    def test_update_mixed_script_flag(self):
        created = ladder_svc.create_ladder(
            at_number=1, words=['СТАРТ', 'HELLO', 'ФИНИШ'], hints=['a', 'b']
        )
        self.assertFalse(created['mixed_script'])
        detail = ladder_svc.update_ladder(
            created['link_id'],
            words=['СТАРТ', 'HELLO', 'ФИНИШ'],
            hints=['a', 'b'],
            mixed_script=True,
        )
        self.assertTrue(detail['mixed_script'])
        task = Task.objects.get(pk=detail['task_id'])
        data = json.loads(task.checker_data)
        self.assertTrue(data.get('mixed_script'))
        rows = ladder_svc.list_ladder_rows()
        self.assertTrue(any(r.number == created['number'] and r.mixed_script for r in rows))
        detail2 = ladder_svc.update_ladder(
            created['link_id'],
            words=['СТАРТ', 'HELLO', 'ФИНИШ'],
            hints=['a', 'b'],
            mixed_script=False,
        )
        self.assertFalse(detail2['mixed_script'])
        data2 = json.loads(Task.objects.get(pk=detail2['task_id']).checker_data)
        self.assertNotIn('mixed_script', data2)

    def test_update_intro_is_important_flag(self):
        created = ladder_svc.create_ladder(at_number=1, words=['АА', 'ББ'], hints=['x'])
        self.assertFalse(created['intro_is_important'])
        detail = ladder_svc.update_ladder(
            created['link_id'],
            words=['АА', 'ББ'],
            hints=['x'],
            intro='Все подсказки буквенные',
            intro_is_important=True,
        )
        self.assertTrue(detail['intro_is_important'])
        self.assertTrue(Task.objects.get(pk=detail['task_id']).text_is_important)
        rows = ladder_svc.list_ladder_rows()
        self.assertTrue(any(r.link_id == created['link_id'] and r.intro_is_important for r in rows))
        detail2 = ladder_svc.update_ladder(
            created['link_id'], words=['АА', 'ББ'], hints=['x'], intro='Тема',
        )
        self.assertFalse(detail2['intro_is_important'])

    def test_set_publish_start_shifts_dates(self):
        ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        ladder_svc.set_publish_start('2026-08-01')
        rows = ladder_svc.list_ladder_rows()
        self.assertEqual(rows[0].publish_date, '2026-08-01')
        self.assertEqual(rows[1].publish_date, '2026-08-02')

    def test_published_flag(self):
        ladder_svc.set_publish_start('2026-07-08')
        ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        now = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        rows = ladder_svc.list_ladder_rows(now=now)
        self.assertTrue(rows[0].is_published)
        self.assertTrue(rows[0].is_today)
        self.assertFalse(rows[1].is_published)


class LadderSupportViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        _ensure_reference_rows()
        cls.game = _make_ladder_game()
        cls.staff = User.objects.create_user('ladder_staff', 's@ex.com', 'secret')
        Profile.objects.create(user=cls.staff, first_name='S', last_name='T')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(cls.staff)

    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username='ladder_staff', password='secret'))
        ladder_svc.set_publish_start('2099-01-01')

    def test_dashboard_renders(self):
        ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        response = self.client.get(reverse('support:ladders'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Лесенки')
        self.assertContains(response, 'id="dc-rows"')
        self.assertContains(response, 'js/support_ladders.js')

    def test_accepted_offer_telegram_stays_on_schedule(self):
        from games.club.offers.ladder import accept_offer, create_offer, send_offer, update_offer_content

        author = User.objects.create_user('arina', password='x')
        Profile.objects.create(
            user=author,
            first_name='Арина',
            last_name='Коваленко',
            telegram_handle='astrolabe12',
            telegram_verified=True,
        )
        offer = create_offer(author)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ'],
            hints=['к→р'],
            author='Арина Коваленко',
        )
        send_offer(offer)
        offer = accept_offer(offer)
        response = self.client.get(reverse('support:ladders'))
        self.assertEqual(response.status_code, 200)
        linked = response.context['console_config']['offerByLink'][str(offer.accepted_link_id)]
        self.assertEqual(linked['status'], 'accepted')
        self.assertEqual(linked['telegram_handle'], 'astrolabe12')
        self.assertContains(response, 'astrolabe12')

    def _accepted_author_ladder(self, username):
        from games.club.offers.ladder import (
            accept_offer,
            create_offer,
            send_offer,
            update_offer_content,
        )

        author = User.objects.create_user(username, password='x')
        Profile.objects.create(
            user=author,
            first_name='Влад',
            last_name='Чесноков',
            telegram_handle=username,
            telegram_verified=True,
        )
        offer = create_offer(author)
        update_offer_content(offer, words=['КОТ', 'РОТ'], hints=['к→р'], author='Влад Чесноков')
        send_offer(offer)
        return accept_offer(offer, at_number=2)

    def test_revision_from_schedule_removes_slot_and_shifts_later_ladders(self):
        first = ladder_svc.create_ladder(at_number=1, words=['ДОМ', 'СОМ'], hints=['x'])
        last = ladder_svc.create_ladder(at_number=2, words=['ЛЕС', 'БЕС'], hints=['x'])
        offer = self._accepted_author_ladder('revision_author')
        link_id = offer.accepted_link_id
        self.assertEqual(GameTaskGroup.objects.get(pk=link_id).number, '2')

        returned = self.client.post(
            reverse('support:ladders_link_revision', args=[link_id]),
            data=json.dumps({'admin_note': 'Поправьте подсказку'}),
            content_type='application/json',
        )
        self.assertEqual(returned.status_code, 200)
        payload = returned.json()
        self.assertEqual([row['id'] for row in payload['revisions']], [offer.pk])
        self.assertEqual(
            [(row['link_id'], row['number']) for row in payload['rows']],
            [(first['link_id'], 1), (last['link_id'], 2)],
        )
        self.assertFalse(GameTaskGroup.objects.filter(pk=link_id).exists())
        offer.refresh_from_db()
        self.assertIsNone(offer.accepted_link_id)
        self.assertEqual(offer.status, LadderOffer.STATUS_DRAFT)
        self.assertEqual(offer.admin_note, 'Поправьте подсказку')
        self.assertTrue(offer.can_author_edit())
        # The content stays with the offer for the author to fix.
        self.assertTrue(Task.objects.filter(task_group_id=offer.task_group_id).exists())

        response = self.client.get(reverse('support:ladders'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['sent_offers_json'], [])
        revisions = response.context['revision_offers_json']
        self.assertEqual([row['id'] for row in revisions], [offer.pk])
        self.assertEqual(revisions[0]['status_label'], 'На доработке')
        self.assertNotIn(str(link_id), response.context['console_config']['offerByLink'])
        self.assertContains(response, 'data-tab="revision"')

    def test_revised_offer_is_scheduled_again_at_the_end(self):
        from games.club.offers.ladder import accept_offer, request_revision, send_offer

        ladder_svc.create_ladder(at_number=1, words=['ДОМ', 'СОМ'], hints=['x'])
        offer = self._accepted_author_ladder('revision_again')
        ladder_svc.create_ladder(at_number=3, words=['ЛЕС', 'БЕС'], hints=['x'])
        request_revision(offer)
        offer.refresh_from_db()
        send_offer(offer)
        offer = accept_offer(offer)
        self.assertEqual(GameTaskGroup.objects.get(pk=offer.accepted_link_id).number, '3')

    def test_published_ladder_cannot_go_back_for_revision(self):
        from games.club.offers.ladder import LadderOfferError, request_revision

        offer = self._accepted_author_ladder('revision_published')
        link_id = offer.accepted_link_id
        ladder_svc.set_publish_start('2020-01-01')
        with self.assertRaisesMessage(LadderOfferError, 'уже вышла'):
            request_revision(offer, admin_note='поздно')
        offer.refresh_from_db()
        self.assertEqual(offer.accepted_link_id, link_id)
        self.assertEqual(offer.status, LadderOffer.STATUS_ACCEPTED)
        self.assertEqual(offer.admin_note, '')
        self.assertTrue(GameTaskGroup.objects.filter(pk=link_id).exists())

        response = self.client.post(
            reverse('support:ladders_link_revision', args=[link_id]),
            data=json.dumps({'admin_note': 'поздно'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        offer.refresh_from_db()
        self.assertEqual(offer.status, LadderOffer.STATUS_ACCEPTED)

    def test_revision_of_deferred_ladder_compacts_deferred_queue(self):
        from games.club.offers.ladder import request_revision

        ladder_svc.create_ladder(at_number=1, words=['ДОМ', 'СОМ'], hints=['x'])
        offer = self._accepted_author_ladder('revision_deferred')
        other = ladder_svc.create_ladder(at_number=3, words=['ЛЕС', 'БЕС'], hints=['x'])
        ladder_svc.defer_ladder(offer.accepted_link_id)
        ladder_svc.defer_ladder(other['link_id'])
        offer.refresh_from_db()
        request_revision(offer)
        offer.refresh_from_db()
        self.assertIsNone(offer.accepted_link_id)
        self.assertEqual(
            GameTaskGroup.objects.get(pk=other['link_id']).deferred_number, '1',
        )

    def test_sent_offer_contains_author_telegram(self):
        from games.club.offers.ladder import create_offer, send_offer, update_offer_content

        author = User.objects.create_user('sent_arina', password='x')
        Profile.objects.create(
            user=author,
            first_name='Арина',
            last_name='Коваленко',
            telegram_handle='sent_astrolabe',
            telegram_verified=True,
        )
        offer = create_offer(author)
        update_offer_content(
            offer,
            words=['КОТ', 'РОТ'],
            hints=['к→р'],
            author='Арина Коваленко',
        )
        send_offer(offer)

        response = self.client.get(reverse('support:ladders'))
        self.assertEqual(response.status_code, 200)
        sent = response.context['sent_offers_json'][0]
        self.assertEqual(sent['telegram_handle'], 'sent_astrolabe')

    def test_reorder_endpoint(self):
        a = ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        b = ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        response = self.client.post(
            reverse('support:ladders_reorder'),
            data=json.dumps({'order': [b['link_id'], a['link_id']]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertEqual(
            [row['link_id'] for row in payload['rows']],
            [b['link_id'], a['link_id']],
        )
        self.assertEqual(GameTaskGroup.objects.get(pk=b['link_id']).number, '1')

    def test_create_and_update_endpoints(self):
        response = self.client.post(
            reverse('support:ladders_create'),
            data=json.dumps({'at_number': 1}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        link_id = response.json()['item']['link_id']
        response = self.client.post(
            reverse('support:ladders_save', kwargs={'link_id': link_id}),
            data=json.dumps({
                'words': ['СНЕГ', 'СМЕХ'],
                'hints': ['вторая буква'],
                'intro': '',
                'author': '',
            }),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['item']['words'], ['СНЕГ', 'СМЕХ'])

    def test_nav_link_present(self):
        response = self.client.get(reverse('support:hub'))
        self.assertContains(response, reverse('support:ladders'))

    def test_delete_future_ladder(self):
        a = ladder_svc.create_ladder(at_number=1, words=['А', 'Б'], hints=['x'])
        b = ladder_svc.create_ladder(at_number=2, words=['В', 'Г'], hints=['y'])
        rows = ladder_svc.delete_ladder(b['link_id'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].link_id, a['link_id'])
        self.assertFalse(GameTaskGroup.objects.filter(pk=b['link_id']).exists())
