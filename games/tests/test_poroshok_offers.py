"""«Создать свой порошок»: черновик, проверка по ссылке, отправка, приём, Бездна."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import Group
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from games.abyss.service import moderate, request_publication, withdraw
from games.club.offers.poroshki import PoroshokOfferError, accept_offer, preview, request_revision, send_offer
from games.console.games.simple_daily_sections import console_for
from games.console.http.constants import POROSHKI_CONSOLE_GROUP
from games.daily.catalog import poroshki as P
from games.models import Attempt, GameTaskGroup, PoroshokOffer, Profile, Task
from games.tests.test_cryptic_offers import _author, _json
from games.tests.test_poroshki import LINES, _poroshki_game

FIELDS = {'lines': LINES, 'answer': 'сбежал', 'answers': '', 'syllable_check': '1', 'comment': 'первый'}


class PreviewTests(SimpleTestCase):
    def test_notes_are_advice_and_problems_block(self):
        good = preview(lines=LINES, answer='сбежал')
        self.assertIsNone(good['problem'])
        self.assertEqual(good['notes'], [])
        rough = preview(lines=LINES.replace('мы шли', 'Мы, шли шли'), answer='сбежал')
        self.assertIsNone(rough['problem'])
        self.assertEqual(len(rough['notes']), 3)
        self.assertIn('Гласных в строке 1: 10', rough['notes'][0])

    def test_what_blocks_sending(self):
        self.assertIn('ровно три строки', preview(lines='одна', answer='сбежал')['problem'])
        self.assertIn('гласных 3', preview(lines=LINES, answer='сбежали')['problem'])
        self.assertIsNone(preview(lines=LINES, answer='сбежали', syllable_check='')['problem'])
        # Команды чекера («?» и «=>») и HTML в ответ не попадают.
        for answer in ('? сбежал', 'у => стал', '<b>сбежал</b>'):
            self.assertIn('только русские буквы', preview(lines=LINES, answer=answer)['problem'])
        self.assertIn('только русские буквы', preview(lines=LINES, answer='сбежал', answers='? провал')['problem'])

    def test_html_is_escaped(self):
        self.assertNotIn('<img', preview(lines='<img src=x>\nб\nв', answer='<img>')['html'])


class OfferBase(TestCase):
    def setUp(self):
        _poroshki_game()
        self.author = _author('por_author')
        self.client.force_login(self.author)

    def _draft(self, **fields):
        offer_id = _json(self.client, 'ui_create_poroshki_create').json()['offer']['id']
        saved = _json(self.client, 'ui_create_poroshki_detail', {**FIELDS, **fields}, offer_id).json()
        self.assertTrue(saved['ok'], saved)
        return PoroshokOffer.objects.get(pk=offer_id)

    def _editor(self, name='por_editor'):
        editor = _author(name)
        editor.groups.add(Group.objects.get_or_create(name=POROSHKI_CONSOLE_GROUP)[0])
        return editor


class OfferFlowTests(OfferBase):
    def test_page_and_hub_link(self):
        self.assertContains(self.client.get('/create_poroshki/'), 'Создать свой порошок')
        self.assertContains(self.client.get('/poroshki/'), '/create_poroshki/')

    def test_a_new_draft_checks_syllables_and_the_box_can_be_cleared(self):
        created = _json(self.client, 'ui_create_poroshki_create').json()['offer']
        self.assertIs(created['syllable_check'], True)
        self.assertFalse(self._draft(syllable_check='').syllable_check)

    def test_draft_link_checks_answers_without_attempts(self):
        from games.puzzles.core.client_spec import verify

        offer = self._draft(answers='провал')
        friend = Client()
        friend.force_login(_author('por_friend'))
        page = friend.get(offer.play_url())
        self.assertContains(page, 'и каждый вечер был привал')
        self.assertContains(page, 'data-poroshok-syllables="2"')
        self.assertContains(page, 'В последней строке 6 букв.')
        self.assertNotContains(page, 'сбежал')
        self.assertEqual(verify(page.context['client_spec'], 'СБЕ-ЖАЛ'), 'Ok')
        self.assertEqual(verify(page.context['client_spec'], 'провал'), 'Ok')
        self.assertEqual(verify(page.context['client_spec'], 'привал'), 'Wrong')
        check = reverse('ui_poroshok_offer_check', args=[offer.share_hash])
        self.assertEqual(friend.post(check, {'text': 'привал'}).json(), {'ok': False})
        self.assertEqual(friend.post(check, {'text': ''}).json(), {'ok': False, 'empty': True})
        self.assertEqual(friend.post(check, {'text': 'Провал'}).json(), {'ok': True, 'answer': 'сбежал'})
        self.assertEqual(friend.post(check, {'give_up': '1'}).json(), {'ok': True, 'answer': 'сбежал'})
        self.assertFalse(Task.objects.filter(answer='сбежал').exists())

    def test_an_unfinished_draft_opens(self):
        page = self.client.get(self._draft(lines='одна', answer='').play_url())
        self.assertContains(page, 'ещё не дописал')

    def test_send_notifies_admin_and_editors(self):
        editor = self._editor()
        Profile.objects.filter(user=editor).update(telegram_user_id=556)
        refused = self._draft(answer='сбежали')
        self.assertIn('гласных 3', _json(self.client, 'ui_create_poroshki_send', {}, refused.pk).json()['error'])
        offer = self._draft()
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True) as admin, \
                patch('games.ops.telegram.transport.api.send_message', return_value=True) as dm, \
                self.captureOnCommitCallbacks(execute=True):
            sent = _json(self.client, 'ui_create_poroshki_send', {}, offer.pk).json()
        self.assertEqual(sent['offer']['status'], 'sent')
        self.assertIn('Новый порошок', admin.call_args.args[0])
        self.assertEqual(
            admin.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['callback_data'],
            'offer:poroshki.accept:{}'.format(offer.pk),
        )
        self.assertEqual(dm.call_args.args[0], 556)
        self.assertEqual(_json(self.client, 'ui_create_poroshki_detail', FIELDS, offer.pk).status_code, 400)

    def test_editor_accepts_and_the_day_is_signed_by_the_player(self):
        from games.ops.telegram.channels.puzzle_text import poroshok_lines

        _poroshki_game(start='2099-12-04')
        offer = self._draft(answers='провал')
        send_offer(offer)
        staff = Client()
        staff.force_login(self._editor())
        dashboard = staff.get('/support/poroshki/')
        self.assertContains(dashboard, 'Предложения игроков')
        self.assertIn('сбежал', dashboard.context['offers_json'][0]['poem_html'])
        accepted = _json(staff, 'support:poroshki_offer_accept', {}, offer.pk).json()
        self.assertTrue(accepted['ok'], accepted)
        self.assertEqual(accepted['offers'], [])
        offer.refresh_from_db()
        link = offer.accepted_link
        self.assertEqual((offer.status, link.number, link.share_hash), ('accepted', '1', offer.share_hash))
        task = Task.objects.get(task_group_id=link.task_group_id)
        self.assertEqual(task.checker_data, 'сбежал\nпровал')
        self.assertEqual(list(link.task_group.authors.all()), [self.author.profile])
        self.assertEqual(P.author_byline(task)['name'], 'Ира Криптикова')
        # Источника нет, и день всё равно готов к посту и правится в консоли.
        self.assertTrue(poroshok_lines(task)[1])
        console = console_for(P.POROSHKI_GAME_ID)
        console.update(link.pk, fields={'answers': 'провал\nпривал'})
        task.refresh_from_db()
        self.assertTrue(task.tags[P.PLAYER_TAG])
        self.assertEqual(list(link.task_group.authors.all()), [self.author.profile])
        with self.assertRaisesMessage(PoroshokOfferError, 'уже обработан'):
            accept_offer(offer)
        console.delete(link.pk)
        offer.refresh_from_db()
        self.assertEqual((offer.status, offer.accepted_link_id), ('sent', None))

    def test_revision_and_strangers(self):
        offer = self._draft()
        stranger = Client()
        stranger.force_login(_author('por_stranger'))
        self.assertEqual(_json(stranger, 'ui_create_poroshki_detail', FIELDS, offer.pk).status_code, 404)
        self.assertEqual(_json(stranger, 'ui_create_poroshki_send', {}, offer.pk).status_code, 404)
        send_offer(offer)
        self.assertEqual(_json(stranger, 'support:poroshki_offer_accept', {}, offer.pk).status_code, 403)
        self.assertFalse(GameTaskGroup.objects.filter(share_hash=offer.share_hash).exists())
        request_revision(offer, admin_note='Рифма слабая')
        offer.refresh_from_db()
        self.assertEqual((offer.status_label, offer.admin_note), ('На доработке', 'Рифма слабая'))

    def test_a_player_waits_after_ten_pending_offers(self):
        for _ in range(10):
            send_offer(self._draft())
        with self.assertRaisesMessage(PoroshokOfferError, 'Дождитесь ответа'):
            send_offer(self._draft())

    def test_author_hears_about_the_decision(self):
        _poroshki_game(start='2099-12-04')
        offer = self._draft()
        send_offer(offer)
        accept_offer(offer)
        self.assertContains(self.client.get('/notifications/'), 'Ваш порошок приняли')

    def test_telegram_buttons_know_the_poroshok(self):
        from games.ops.telegram.bot.offers import handle_offer_callback, handle_revision_reply

        _poroshki_game(start='2099-12-04')
        first, second = self._draft(), self._draft()
        send_offer(first)
        send_offer(second)
        api = 'games.ops.telegram.transport.api.'
        with patch(api + 'answer_callback_query'), patch(api + 'edit_message_reply_markup'), \
                patch(api + 'send_message') as message:
            handle_offer_callback('poroshki.accept', first.pk, 'cb', 1, 2)
            handle_offer_callback('poroshki.revise', second.pk, 'cb', 1, 2)
            prompt = message.call_args.args[1]
            self.assertTrue(handle_revision_reply({'text': 'Рифма', 'chat': {'id': 1}, 'message_id': 3}, prompt))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status, second.admin_note), ('accepted', 'draft', 'Рифма'))


@override_settings(ABYSS_PUBLIC=True)
class AbyssTests(OfferBase):
    def setUp(self):
        super().setUp()
        self.offer = self._draft()
        moderate(request_publication('poroshki', self.offer, self.author).pk, approve=True)
        self.offer.refresh_from_db()
        self.task = Task.objects.get(task_group_id=self.offer.task_group_id)
        self.player = _author('por_player')
        self.page = Client()
        self.page.force_login(self.player)

    def _send(self, text):
        return self.page.post('/send_attempt/{}/'.format(self.task.pk), {'text': text, 'game_id': 'poroshki'})

    def test_plays_by_number_with_results_and_no_hash(self):
        html = self.page.get('/abyss/poroshki/b-1/').content.decode()
        self.assertIn('и каждый вечер был привал', html)
        self.assertIn('data-abyss-plaque', html)
        self.assertNotIn(self.offer.share_hash, html)
        self.assertNotIn('сбежал', html)
        self.assertIn('/abyss/poroshki/b-1/timing/', html)
        answer = self._send('сбежал')
        self.assertIn('Порошок №Б-1', ''.join(answer.json()['update_task_html_new'].values()))
        self.assertTrue(Attempt.manager.filter(task=self.task, user=self.player, status='Ok').exists())
        self.assertEqual(self.page.get('/abyss/poroshki/b-1/results/').status_code, 200)
        self.assertEqual(self.page.get('/abyss/poroshki/b-1/statistics/').status_code, 200)
        self.assertContains(self.page.get('/abyss/'), 'мы шли в поход на три недели')
        # «Сдаться» черновика не выдаёт ответ мимо попыток.
        check = reverse('ui_poroshok_offer_check', args=[self.offer.share_hash])
        self.assertEqual(self.page.post(check, {'give_up': '1'}).status_code, 404)
        self.assertEqual(self.client.get(self.offer.play_url()).context['back_url'], '/create_poroshki/')

    def test_the_answer_is_locked_but_the_rest_can_change(self):
        refused = _json(self.client, 'ui_create_poroshki_detail', {**FIELDS, 'answer': 'провал'}, self.offer.pk)
        self.assertIn('последнюю строку не поменять', refused.json()['error'])
        withdraw('poroshki', self.offer, self.author)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'draft')
        self.assertTemplateUsed(self.client.get(self.offer.play_url()), 'site/poroshok_offer_play.html')

    def test_accepted_endings_survive_the_authors_edit(self):
        from games.gameplay.answer_suggestions import ACCEPT, decide, edition_title, propose

        self._send('сбежал')
        with patch('games.gameplay.answer_suggestions.deliver'):
            suggestion, _created = propose(self.task, text='провал', user=self.player)
        self.assertEqual(edition_title(suggestion), 'Порошок №Б-1')
        decide(suggestion.pk, ACCEPT)
        saved = _json(self.client, 'ui_create_poroshki_detail', {**FIELDS, 'answers': 'привал'}, self.offer.pk)
        self.assertTrue(saved.json()['ok'], saved.content)
        self.task.refresh_from_db()
        self.assertEqual(self.task.checker_data, 'сбежал\nпривал\nпровал')

    def test_sent_with_consent_moderator_publishes(self):
        from games.abyss.service import publish_offer

        offer = self._draft()
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            sent = _json(self.client, 'ui_create_poroshki_send', {'abyss_fallback': True}, offer.pk)
        self.assertEqual(sent.status_code, 200, sent.content[:300])
        self.assertEqual(sent.json()['offer']['abyss']['status'], 'fallback')
        offer.refresh_from_db()
        self.assertEqual(publish_offer('poroshki', offer).status, 'published')
