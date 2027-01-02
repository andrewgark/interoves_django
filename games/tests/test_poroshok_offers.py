"""«Создать свой порошок»: черновик, проверка по ссылке, отправка, приём, Бездна."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import Group
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from games.abyss.service import moderate, request_publication, withdraw
from games.club.offers.poroshki import PoroshokOfferError, accept_offer, preview, request_revision, send_offer
from games.console.games.simple_daily_sections import console_for
from games.console.http.constants import POROSHKI_CONSOLE_GROUP
from games.daily.catalog import poroshki as P
from games.models import Attempt, Game, GameTaskGroup, PoroshokOffer, Profile, Task
from games.tests.test_cryptic_offers import _author, _json
from games.tests.test_poroshki import EXTERNAL, LINES, SPLIT_LINES, _poroshki_game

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
            self.assertIn('только буквы', preview(lines=LINES, answer=answer)['problem'])
        self.assertIn('только буквы', preview(lines=LINES, answer='сбежал', answers='? провал')['problem'])
        # Концовка латиницей: слоги не считаем.
        self.assertIsNone(preview(lines=LINES, answer='my love')['problem'])

    def test_html_is_escaped(self):
        self.assertNotIn('<img', preview(lines='<img src=x>\nб\nв', answer='<img>')['html'])


# Другие строки: один и тот же стих дважды не отправить (games.club.offers.duplicates).
def _poem(seed):
    words = ('берёза', 'паровоз', 'лимонад', 'чемодан', 'сугроб', 'дирижёр', 'кефир', 'маяк', 'ёжик', 'фонтан', 'шкаф', 'грузовик')
    return '\n'.join('{} {} {}'.format(words[(seed + i) % 12], words[(seed * 5 + i * 3) % 12], words[(seed * 7 + i) % 12]) for i in range(3))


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
        self.assertContains(page, 'В последней строке 6 букв: <span class="poroshok-hint__mask">◼◼◼◼◼◼</span>')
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

    def test_an_answer_that_starts_in_the_third_line(self):
        from games.puzzles.core.client_spec import verify

        offer = self._draft(lines=SPLIT_LINES + ' би', answer='-оло / гия')
        page = self.client.get(offer.play_url())
        self.assertContains(page, 'poroshok__gap-line--glued')
        self.assertContains(page, 'data-poroshok-vowels="2"')
        self.assertContains(page, 'В третьей строке 3 буквы, в последней 3 буквы')
        self.assertNotContains(page, 'оло')
        self.assertEqual(verify(page.context['client_spec'], 'олог / ия'), 'Ok')
        check = reverse('ui_poroshok_offer_check', args=[offer.share_hash])
        self.assertEqual(
            self.client.post(check, {'text': 'оло / гия'}).json(), {'ok': True, 'answer': 'гия', 'answer_head': 'оло'})
        data = preview(lines=offer.lines, answer=offer.answer)
        self.assertIsNone(data['problem'])
        self.assertEqual((data['gap'], data['notes']), ('Третья строка: 7 + 2 = 9 слогов', []))
        self.assertIn('би<span', data['html'])
        _poroshki_game(start='2099-12-04')
        send_offer(offer)
        accept_offer(offer)
        offer.refresh_from_db()
        task = Task.objects.get(task_group_id=offer.accepted_link.task_group_id)
        self.assertEqual(task.checker_data, '-оло / гия')
        # Проверка слогов выключена: требовать нечего, но сколько их, поле пишет.
        loose = self._draft(lines=SPLIT_LINES, answer='биоло / гия', syllable_check=False)
        self.assertContains(
            self.client.get(loose.play_url()), 'data-poroshok-vowels="0" data-poroshok-size="3"')
        # Без последней строки решать нечего.
        half = self._draft(lines=SPLIT_LINES, answer='биоло / ')
        self.assertContains(self.client.get(half.play_url()), 'ещё не дописал')

    def test_an_unfinished_draft_opens(self):
        page = self.client.get(self._draft(lines='одна', answer='').play_url())
        self.assertContains(page, 'ещё не дописал')

    def test_send_notifies_admin_and_editors(self):
        editor = self._editor()
        Profile.objects.filter(user=editor).update(telegram_user_id=556)
        refused = self._draft(answer='сбежали')
        self.assertIn('гласных 3', _json(self.client, 'ui_create_poroshki_send', {}, refused.pk).json()['error'])
        offer = self._draft()
        with patch('games.ops.telegram.bot.notify.send_admin_message_result', return_value={'message_id': 7}) as admin, \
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
        self.assertContains(dashboard, 'data-tab="revision"')
        self.assertIn('сбежал', dashboard.context['sent_offers_json'][0]['poem_html'])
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
        for seed in range(10):
            send_offer(self._draft(lines=_poem(seed)))
        with self.assertRaisesMessage(PoroshokOfferError, 'Дождитесь ответа'):
            send_offer(self._draft(lines=_poem(10)))

    def test_author_hears_about_the_decision(self):
        _poroshki_game(start='2099-12-04')
        offer = self._draft()
        send_offer(offer)
        accept_offer(offer)
        self.assertContains(self.client.get('/notifications/'), 'Ваш порошок приняли')

    def test_telegram_buttons_know_the_poroshok(self):
        from games.ops.telegram.bot.offers import handle_offer_callback, handle_revision_reply

        _poroshki_game(start='2099-12-04')
        first, second = self._draft(), self._draft(lines=_poem(1))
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
        # Пока порошок никто, кроме автора, не начинал, опечатку в концовке можно исправить
        # (автор Б-1 2026-12-30 не смог и выложил порошок заново под другим номером).
        fixed = _json(self.client, 'ui_create_poroshki_detail', {**FIELDS, 'answer': 'провал'}, self.offer.pk)
        self.assertEqual(fixed.status_code, 200, fixed.content)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.answer, 'провал')
        self.assertEqual(self._send('провал').status_code, 200)
        refused = _json(self.client, 'ui_create_poroshki_detail', {**FIELDS, 'answer': 'сбежал'}, self.offer.pk)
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


class DuplicateTests(OfferBase):
    """Повтор ищем по трём строкам: автору — только открытое, редактору — всё."""

    def _day(self, *, published):
        game = Game.objects.get(pk=P.POROSHKI_GAME_ID)
        game.tags = {**game.tags, 'poroshki_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        console_for('poroshki').create(at_number=1, fields={**EXTERNAL, 'lines': LINES})
        if published:
            game.refresh_from_db()
            game.tags = {**game.tags, 'poroshki_publish_start': '2020-01-01T00:00:00+03:00'}
            game.save(update_fields=['tags'])

    def _note(self, offer_id=None, lines=LINES):
        return _json(self.client, 'ui_create_poroshki_preview', {
            **FIELDS, 'lines': lines, 'offer_id': offer_id,
        }).json()['duplicate']

    def test_a_published_poem_is_named_and_refused_even_with_a_typo(self):
        self._day(published=True)
        typo = LINES.replace('каждый вечер', 'кажный вечер').upper() + '!'
        for lines in (LINES, typo):
            note = self._note(lines=lines)
            self.assertTrue(note['blocks'])
            self.assertIn('№1', note['text'])
            self.assertEqual(note['url'], '/poroshki/1/')
        self.assertIsNone(self._note(lines='мы шли в поход на три недели\nа дома ждал голодный кот\nи почтальон принёс газету'))
        offer = self._draft()
        with self.assertRaisesMessage(PoroshokOfferError, 'уже был'):
            send_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(offer.status, 'draft')

    def test_a_future_day_is_told_to_editors_only(self):
        from games.club.offers import editors, poroshki
        from games.ops.telegram.bot.notify import format_poroshok_offer_message

        self._day(published=False)
        offer = self._draft()
        self.assertIsNone(self._note(offer.pk))
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            offer = send_offer(offer)
        [row] = editors.payload(poroshki)['offers']
        self.assertEqual(len(row['duplicates']), 1)
        self.assertIn('стоит в расписании, №1', row['duplicates'][0]['text'])
        self.assertIn('Дубль: стоит в расписании, №1', format_poroshok_offer_message(offer))
        self.assertTrue(self._note()['blocks'])
        self.client.force_login(_author('por_rival'))
        self.assertIsNone(self._note())
        self.assertIsNone(self._note(offer.pk))


class ConsoleAuthorTests(OfferBase):
    def test_rows_name_the_author_and_the_source(self):
        console = console_for('poroshki')
        console.create(at_number=1, fields=EXTERNAL)
        offer = self._draft(lines='первая строка\nвторая строка\nтретья строка')
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            send_offer(offer)
        offer.refresh_from_db()
        accept_offer(offer)
        with patch.object(type(console), '_default_author', return_value=self.author.profile):
            console.create(at_number=3, fields={
                **EXTERNAL, 'lines': 'раз\nдва\nтри', 'author': '', 'source_url': '', 'own': '1',
            })
        external, player, own = console.rows()
        self.assertEqual(external.author, 'H_N muzz Бартос')
        self.assertTrue(external.source_url)
        self.assertTrue(external.source_label)
        self.assertNotIn('Бартос', external.summary)
        self.assertEqual(player.author, own.author)
        self.assertTrue(own.author)


class EditorConsoleTests(OfferBase):
    """Консоль предложений, как у Лесенок: правка, приём, возврат принятого."""

    def setUp(self):
        super().setUp()
        _poroshki_game(start='2099-12-04')
        self.offer = self._draft(answers='провал')
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            send_offer(self.offer)
        self.staff = Client()
        self.staff.force_login(self._editor())

    def _call(self, op, body=None, pk=None):
        return _json(self.staff, 'support:poroshki_' + op, body, pk or self.offer.pk)

    def test_edit_keeps_the_comment_and_checks_the_poem(self):
        body = {'lines': LINES, 'answer': 'удрал', 'answers': '', 'syllable_check': '1'}
        saved = self._call('offer_save', body).json()
        self.assertEqual((saved['offer']['answer'], saved['offer']['comment']), ('удрал', 'первый'))
        self.assertEqual(saved['offer']['telegram_handle'], 'por_author')
        self.assertIn('две', self._call('offer_save', {**body, 'answer': 'сбежали'}).json()['error'])
        self.offer.refresh_from_db()
        self.assertEqual((self.offer.answer, self.offer.syllable_check), ('удрал', True))

    def test_a_partial_save_does_not_untick_the_syllable_check(self):
        self.assertTrue(self._call('offer_save', {'answer': 'удрал'}).json()['ok'])
        self.offer.refresh_from_db()
        self.assertTrue(self.offer.syllable_check)

    def test_unsent_drafts_and_strangers_are_refused(self):
        draft = self._draft(lines=_poem(3))
        self.assertEqual(self._call('offer_save', {'answer': 'удрал'}, draft.pk).status_code, 400)
        self.assertEqual(self._call('offer_revision', {}, draft.pk).status_code, 400)
        self.assertEqual(self._call('link_revision', {}, 10 ** 6).status_code, 404)
        for op in ('offer_save', 'offer_revision', 'offer_accept'):
            self.assertEqual(_json(self.client, 'support:poroshki_' + op, {}, self.offer.pk).status_code, 403)

    def test_an_accepted_day_goes_back_to_the_author_with_the_editors_changes(self):
        link_id = self._call('offer_accept').json()['offer']['accepted_link_id']
        dashboard = self.staff.get('/support/poroshki/')
        self.assertEqual(dashboard.context['console_config']['offerByLink'][str(link_id)]['telegram_handle'], 'por_author')
        console = console_for('poroshki')
        console.update(link_id, fields={'answers': 'удрал'})
        console.create(at_number=2, fields={**EXTERNAL, 'lines': _poem(4)})
        back = self._call('link_revision', {'admin_note': 'Рифма'}, link_id).json()
        self.assertEqual([row['number'] for row in back['rows']], [1])
        self.assertEqual(([row['id'] for row in back['revisions']], back['offers']), ([self.offer.pk], []))
        self.offer.refresh_from_db()
        self.assertEqual((self.offer.status_label, self.offer.admin_note, self.offer.answers, self.offer.syllable_check),
                         ('На доработке', 'Рифма', 'удрал', True))
        with patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True):
            send_offer(self.offer)
        self.assertTrue(self._call('offer_accept').json()['ok'])

    def test_a_published_day_stays(self):
        link_id = self._call('offer_accept').json()['offer']['accepted_link_id']
        game = Game.objects.get(pk=P.POROSHKI_GAME_ID)
        game.tags = {**game.tags, 'poroshki_publish_start': '2020-12-04T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        refused = self._call('link_revision', {}, link_id)
        self.assertEqual(refused.status_code, 400)
        self.assertIn('уже вышел', refused.json()['error'])
        self.offer.refresh_from_db()
        self.assertEqual((self.offer.status, self.offer.accepted_link_id), ('accepted', link_id))


class EnglishTests(SimpleTestCase):
    def test_menu_and_hub_strings_are_translated(self):
        from games.sections.hub import SECTION_HUB_META
        from games.site.ui_copy import ui

        meta = SECTION_HUB_META['poroshki']
        for key in ('title', 'description', 'cta_today', 'cta_latest', 'all_link_label', 'create_label'):
            self.assertNotEqual(ui(meta[key], 'en'), meta[key], key)


class AnotherEditionTests(OfferBase):
    def test_first_opens_a_free_edition_not_finished_yet(self):
        console = console_for('poroshki')
        console.create(at_number=1, fields=EXTERNAL)
        hint = {'daily_player': {'days': 1}, 'game': Game.objects.get(pk='poroshki')}
        card = 'site/partials/another_game_hint.html'
        self.assertIn('data-cross-only data-other-game', render_to_string(card, hint))
        console.create(at_number=2, fields={**EXTERNAL, 'lines': 'раз\nдва\nтри'})
        html = render_to_string(card, hint)
        self.assertNotIn('data-cross-only data-other-game', html)
        self.assertIn('href="/poroshki/first/"', html)
        self.assertEqual(self.client.get('/poroshki/first/')['Location'], '/poroshki/2/')
        task = Task.objects.get(task_group__label='poroshki:2')
        self.client.post('/send_attempt/{}/'.format(task.pk), {'text': task.answer, 'game_id': 'poroshki'})
        self.assertEqual(self.client.get('/poroshki/first/')['Location'], '/poroshki/1/')


class SocialCaptionTests(SimpleTestCase):
    def test_a_post_without_text_is_named_after_its_game(self):
        from games.ops.social.models import SocialQueuePost
        from games.ops.social.publish import _filename, _plain_caption

        for source, title, filename in (
            ('poroshki', 'Порошок №5', 'poroshok-5.png'), ('cryptic', 'Криптик №5', 'cryptic-5.png'),
            ('word_salad', 'Салатик №5', 'salad-5.png'), ('advent', 'Advent Puzzle Hunt, Day 5', 'advent-5.png'),
            ('ladder', 'Лесенка №5', 'ladder-5.png'), ('manual', 'Лесенка №5', 'ladder-5.png'),
        ):
            post = SocialQueuePost(source=source, ladder_number=5, play_url='https://x/5/')
            self.assertEqual(_plain_caption(post), title + '\nhttps://x/5/')
            self.assertEqual(_filename(post), filename)
