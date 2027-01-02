"""Порошки: консоль (автор, источник, слоги, пачка), страница дня, подсказки, пост и картинка."""

from __future__ import annotations

import json
from datetime import datetime
from io import StringIO

from django.test import Client, SimpleTestCase, TestCase

from games.console.games.simple_daily import SimpleDailyError
from games.console.games.simple_daily_sections import console_for, parse_poroshki_bulk
from games.daily.catalog import poroshki as P
from games.daily.page.section import MOSCOW
from games.models import Attempt, Game, GameTaskGroup, Hint, Profile, Project, Task
from games.tests.test_advent import _user

LINES = 'мы шли в поход на три недели\nи каждый вечер был привал\nа утром долго собирали'
EXTERNAL = {
    'lines': LINES, 'answer': 'устал', 'author': 'H_N muzz Бартос',
    'source_url': 'https://poetory.ru/content/1', 'syllable_check': '1',
}


def _poroshki_game(start='2020-12-04'):
    project, _ = Project.objects.get_or_create(id='sections')
    game, _ = Game.objects.update_or_create(
        id=P.POROSHKI_GAME_ID,
        defaults={
            'name': 'Порошки', 'outside_name': 'Порошки', 'project': project, 'author': 'Interoves',
            'is_ready': True, 'is_playable': True, 'is_tournament': False, 'requires_ticket': False,
            'tags': {P.POROSHKI_PUBLISH_START_TAG: start} if start else {},
        },
    )
    GameTaskGroup.objects.filter(game=game).delete()
    return game


class TextTests(SimpleTestCase):
    def test_syllables_and_letters(self):
        self.assertEqual(P.syllable_count('Е Ё'), 2)
        self.assertEqual(P.letters_hint_text('врачи'), '5 букв')
        self.assertEqual(P.letters_hint_text('я из'), '2 слова, 1 и 2 буквы')
        self.assertEqual(P.letters_hint_text('рот в рот'), '3 слова, 3, 1 и 3 буквы')
        self.assertEqual(P.letters_hint_text('кое-как'), '6 букв')
        self.assertEqual(P.letters_hint_text('из-за угла'), '2 слова, 4 и 4 буквы')
        self.assertEqual(P.mask_format('я из'), '# ##')
        self.assertEqual(P.mask_format('кое-как'), '###-###')
        self.assertEqual(P.mask_format('из-за  угла'), '##-## ####')
        self.assertEqual(P.mask_cells('я из'), '◼ ◼◼')
        self.assertTrue(P._fits_mask('кое что', 'кое-как'))
        self.assertEqual(P.first_letter('ёлка'), 'Ё')
        self.assertTrue(P._fits_mask('врач', 'врачи'))
        self.assertTrue(P._fits_mask('я и', 'я из'))
        self.assertFalse(P._fits_mask('доктора', 'врачи'))
        self.assertFalse(P._fits_mask('он из', 'я из'))
        self.assertFalse(P._fits_mask('я из', 'врачи'))

    def test_latin_ending(self):
        self.assertEqual(P.letters_hint_text('my love'), '2 слова, 2 и 4 буквы')
        self.assertEqual(P.mask_format('my love'), '## ####')
        self.assertEqual(P.first_letter('ok'), 'O')
        self.assertEqual(P.answer_script('my love'), 'latin')
        self.assertEqual(P.answer_script('я ok'), 'mixed')
        self.assertEqual(P.answer_script('врачи'), 'cyrillic')
        self.assertFalse(P.syllable_rule_applies('my love'))
        self.assertTrue(P.syllable_rule_applies('врачи'))

    def test_source_label(self):
        self.assertEqual(P.source_label('https://www.poetory.ru/content/1'), 'poetory.ru')
        self.assertEqual(P.source_label('https://t.me/igraporoshki/304'), 't.me/igraporoshki')

    def test_attribution(self):
        self.assertIsNone(P.attribution_error(own=True, author='', source_url=''))
        self.assertIn('Мой порошок', P.attribution_error(own=True, author='Кто-то', source_url=''))
        self.assertIn('автора', P.attribution_error(own=False, author='', source_url=''))
        self.assertIn('ссылка', P.attribution_error(own=False, author='Кто-то', source_url=''))
        self.assertIn('https', P.attribution_error(own=False, author='Кто-то', source_url='poetory'))
        self.assertIsNone(P.attribution_error(own=False, author='Кто-то', source_url='https://t.me/x/1'))


class BulkParseTests(SimpleTestCase):
    SHEET = (
        '1\tя думал что врачи\n1\tвторая\n1\tтретья\n1\tврачи\n1\t© H_N muzz Бартос\n'
        '1\thttps://poetory.ru/content/1\n'
        '2\tраз\n2\tдва\n2\tтри\n2\tя из\n2\t© ЮГ\n2\thttps://t.me/igraporoshki/9\n'
    )

    def test_sheet_rows_group_by_number(self):
        days = parse_poroshki_bulk(self.SHEET)
        self.assertEqual(len(days), 2)
        self.assertEqual(days[0]['lines'], 'я думал что врачи\nвторая\nтретья')
        self.assertEqual(days[0]['answer'], 'врачи')
        self.assertEqual(days[0]['author'], 'H_N muzz Бартос')
        self.assertEqual(days[1]['source_url'], 'https://t.me/igraporoshki/9')

    def test_blank_lines_split_blocks_without_numbers(self):
        text = 'а\nб\nв\nгд\n© А\nhttps://a.ru/1\n\nе\nж\nз\nик\n© Б\nhttps://b.ru/2'
        self.assertEqual([d['answer'] for d in parse_poroshki_bulk(text)], ['гд', 'ик'])

    def test_a_short_block_names_itself(self):
        with self.assertRaisesMessage(SimpleDailyError, 'Блок 1 («а»): нужно 4 строки стиха, а их 3'):
            parse_poroshki_bulk('а\nб\nв\n© А\nhttps://a.ru/1')


class ConsoleTests(TestCase):
    def setUp(self):
        _poroshki_game()
        self.console = console_for(P.POROSHKI_GAME_ID)
        self.default_author = _user('andrei')
        Profile.objects.filter(user=self.default_author).update(first_name='Андрей', last_name='Гаркавый')

    def test_external_poroshok_keeps_author_source_and_hints(self):
        item = self.console.create(at_number=1, fields={**EXTERNAL, 'answers': 'провал', 'keep_going': 'провалы => Почти'})
        task = Task.objects.get(task_group_id=item['task_group_id'])
        self.assertEqual(task.tags['author'], 'H_N muzz Бартос')
        self.assertEqual(task.tags[P.SOURCE_TAG], 'https://poetory.ru/content/1')
        self.assertEqual(P.task_lines(task), LINES.split('\n'))
        self.assertEqual(task.checker_data, 'устал\nпровал\n? провалы => Почти')
        self.assertEqual(task.points, 4)
        hints = sorted(Hint.objects.filter(task=task), key=lambda h: h.number)
        # «устал»: буквы со второй по четвёртую, последнюю не продаём.
        self.assertEqual([h.desc for h in hints], [*P.HINT_DESCS, 'буква 2', 'буква 3', 'буква 4'])
        self.assertEqual({h.points_penalty for h in hints}, {1})
        self.assertEqual(list(hints[2].required_hints.all()), [hints[1]])
        self.assertEqual(list(hints[1].required_hints.all()), [hints[0]])
        self.assertEqual(self.console.detail(item['link_id'])['fields']['answers'], 'провал')
        # Чужой автор: автор раздела днём не записан.
        self.assertFalse(task.task_group.authors.exists())

    def test_form_asks_for_each_line_of_the_answer(self):
        editor = _user('poroshki_editor')
        editor.is_staff = editor.is_superuser = True
        editor.save()
        client = Client()
        client.force_login(editor)
        page = client.get('/support/poroshki/')
        self.assertContains(page, 'Ответ раскидан между 3 и 4 строчками', count=2)  # день и предложение
        self.assertContains(page, '<input type="hidden" data-day-field="answer" data-split-value>', html=True)
        self.assertContains(page, '<input type="hidden" data-offer-field="answer" data-split-value>', html=True)
        self.assertContains(page, 'js/split_answer_form.js')

    def test_author_or_own_is_required(self):
        with self.assertRaisesMessage(SimpleDailyError, 'Укажите автора'):
            self.console.create(at_number=1, fields={**EXTERNAL, 'author': ''})
        with self.assertRaisesMessage(SimpleDailyError, 'ссылка на источник'):
            self.console.create(at_number=1, fields={**EXTERNAL, 'source_url': ''})
        item = self.console.create(at_number=1, fields={
            **EXTERNAL, 'author': '', 'source_url': '', 'own': '1',
        })
        task = Task.objects.get(task_group_id=item['task_group_id'])
        self.assertEqual(P.author_byline(task)['name'], 'Андрей Гаркавый')

    def test_syllable_check_can_be_switched_off(self):
        with self.assertRaisesMessage(SimpleDailyError, 'выключите проверку двух слогов'):
            self.console.create(at_number=1, fields={**EXTERNAL, 'answer': 'устали'})
        item = self.console.create(at_number=1, fields={**EXTERNAL, 'answer': 'устали', 'syllable_check': ''})
        task = Task.objects.get(task_group_id=item['task_group_id'])
        self.assertFalse(P.syllable_check_on(task))
        self.assertEqual(self.console.detail(item['link_id'])['fields']['syllable_check'], '')

    def test_latin_ending_skips_the_syllable_count(self):
        item = self.console.create(at_number=1, fields={**EXTERNAL, 'answer': 'my love'})
        task = Task.objects.get(task_group_id=item['task_group_id'])
        self.assertTrue(P.syllable_check_on(task))
        hints = sorted(Hint.objects.filter(task=task), key=lambda h: h.number)
        # «mylove»: буквы со второй по пятую.
        self.assertEqual([h.desc for h in hints], [*P.HINT_DESCS, 'буква 2', 'буква 3', 'буква 4', 'буква 5'])
        self.assertIn('2 слова, 2 и 4 буквы, латиницей', hints[0].text)
        self.assertIn('<b>M</b>', hints[1].text)

    def test_bulk_appends_all_or_nothing(self):
        text = BulkParseTests.SHEET
        self.console.create(at_number=1, fields=EXTERNAL)
        rows = self.console.bulk_create(text)
        self.assertEqual([r.number for r in rows], [1, 2, 3])
        bad = text.replace('1\tврачи', '1\tбольница')
        with self.assertRaisesMessage(SimpleDailyError, 'Блок 1: В «больница» гласных 3'):
            self.console.bulk_create(bad)
        self.assertEqual(len(self.console.rows()), 3)


class PlayPageTests(TestCase):
    def setUp(self):
        _poroshki_game()
        item = console_for(P.POROSHKI_GAME_ID).create(at_number=1, fields=EXTERNAL)
        self.task = Task.objects.get(task_group_id=item['task_group_id'])
        self.client = Client()
        self.client.force_login(_user('poroshok_player'))

    def _send(self, text):
        return self.client.post('/send_attempt/{}/'.format(self.task.pk), {'text': text, 'game_id': 'poroshki'})

    def test_poem_with_the_answer_field_and_source_only_after_solving(self):
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'class="poroshok__line">и каждый вечер был привал<')
        self.assertContains(page, 'new-attempt-form--poem')
        self.assertContains(page, 'data-poroshok-syllables="2"')
        self.assertContains(page, '<p class="poroshok__author">©&nbsp;H_N muzz Бартос</p>')
        self.assertNotContains(page, 'poetory.ru/content/1')
        self.assertNotContains(page, 'poroshok__line--answer">устал<')
        self.assertContains(page, 'js/poroshok.js')
        self._send('устал')
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'poroshok__line poroshok__line--answer">устал<')
        self.assertContains(page, 'href="https://poetory.ru/content/1"')
        self.assertContains(page, '>poetory.ru</a>')

    def test_letter_hint_turns_the_field_into_cells(self):
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'Сколько букв в последней строке')
        # The card is redrawn in place after the hint: the mask script is already there.
        self.assertContains(page, 'js/answer_mask.js')
        self.assertNotContains(page, 'data-answer-format="#####"')
        data = self.client.post(
            '/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '1', 'game_id': 'poroshki'},
        ).json()
        self.assertIn('data-answer-format="#####"', data['update_task_html_new'][str(self.task.pk)])
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'В последней строке 5 букв: <span class="poroshok-hint__mask">◼◼◼◼◼</span>')
        self.assertContains(page, 'data-answer-format="#####"')
        self.assertContains(page, 'Первая буква')

    def test_latin_ending_is_solved_and_typed_in_latin_cells(self):
        self.task.answer = self.task.checker_data = 'my love'
        self.task.save()
        P.sync_poroshok_hints(self.task)
        self.client.post('/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': '1', 'game_id': 'poroshki'})
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'data-answer-format="## ####" data-answer-script="latin"')
        self.assertEqual(self._send('My Love').json().get('attempt_status'), 'Ok')

    def _take(self, number):
        return self.client.post(
            '/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': number, 'game_id': 'poroshki'},
        ).json()['status']

    def test_letters_go_on_after_the_first_even_without_points(self):
        self._take('1')
        page = self.client.get('/poroshki/1/')
        self.assertNotContains(page, 'data-choice-form')
        self.assertNotContains(page, 'data-answer-letters')
        self.assertEqual(self._take('902'), 'not_all_required_hints_taken')
        self._take('2')
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'data-answer-letters="У"')
        self.assertContains(page, 'Открыть 2-ю букву')
        self.assertContains(page, 'give-up-btn')
        for number in ('902', '903', '904'):
            self.assertEqual(self._take(number), 'ok')
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'data-answer-letters="УСТА"')
        self.assertContains(page, '2-я буква — <b>С</b>.')
        self.assertContains(page, '4-я буква — <b>А</b>.')
        self.assertNotContains(page, 'cryptic-hint-btn')
        self._send('устал')
        info = Attempt.manager.get_attempts_info(
            team=None, user=page.wsgi_request.user, task=self.task, mode='general',
            game=Game.objects.get(pk=P.POROSHKI_GAME_ID),
        )
        self.assertTrue(info.is_solved())
        self.assertEqual(info.get_result_points(), 0)

    def test_backfill_adds_letters_and_keeps_taken_hints(self):
        from django.core.management import call_command

        self._take('1')
        before = set(Hint.objects.filter(task=self.task, number__in=['1', '2']).values_list('pk', flat=True))
        Hint.objects.filter(task=self.task, number__startswith='90').delete()
        call_command('poroshki_hints_backfill', stdout=StringIO())
        self.assertEqual(Hint.objects.filter(task=self.task).count(), 2)
        call_command('poroshki_hints_backfill', '--apply', stdout=StringIO())
        self.assertEqual(Hint.objects.filter(task=self.task).count(), 5)
        self.assertEqual(
            set(Hint.objects.filter(task=self.task, number__in=['1', '2']).values_list('pk', flat=True)), before)
        self.assertContains(self.client.get('/poroshki/1/'), 'data-answer-format="#####"')

    def test_share_card_has_the_lines_and_no_answer(self):
        self._send('устал')
        page = self.client.get('/poroshki/1/').content.decode()
        self.assertIn('🪶', page)
        self.assertIn('Порошок №1', page)
        start = page.index('data-share-card="') + len('data-share-card="')
        import html as html_lib

        payload = json.loads(html_lib.unescape(page[start:page.index('"', start)]))
        self.assertEqual(payload['kind'], 'poroshki')
        self.assertEqual(payload['lines'][1], 'и каждый вечер был привал')
        self.assertEqual(payload['author'], 'H_N muzz Бартос')
        self.assertNotIn('устал', json.dumps(payload, ensure_ascii=False))


class ChannelPostTests(TestCase):
    def setUp(self):
        _poroshki_game(start='2026-12-30')
        console_for(P.POROSHKI_GAME_ID).create(at_number=1, fields={**EXTERNAL, 'lines': LINES.replace('недели', 'недели <b>')})

    def test_caption_and_time(self):
        from games.notifications.daily import channel_clock
        from games.ops.telegram.channels import poroshki
        from games.ops.telegram.channels.daily_post import load_channel_post

        edition = poroshki.resolve_today_poroshok(datetime(2026, 12, 30, 0, 15, tzinfo=MOSCOW))
        self.assertEqual(edition.number, 1)
        caption = poroshki.build_caption(edition)
        self.assertIn('🪶 <b>Порошок №1</b>', caption)
        self.assertIn('<i>мы шли в поход на три недели &lt;b&gt;\nи каждый вечер был привал\n', caption)
        self.assertIn('© H_N muzz Бартос', caption)
        self.assertNotIn('poetory', caption)
        self.assertNotIn('устал', caption)
        self.assertTrue(caption.endswith('/poroshki/1/'))
        spec = load_channel_post('poroshki')
        self.assertTrue(spec.other_networks)
        at = poroshki.publish_at_for_date(edition.edition_date)
        self.assertEqual(at.astimezone(MOSCOW).strftime('%H:%M'), '12:30')
        self.assertEqual(channel_clock('poroshki').strftime('%H:%M'), '12:30')

    def test_review_flags_a_missing_source(self):
        from games.ops.telegram.channels.puzzle_text import poroshok_lines

        task = Task.objects.get(task_group=GameTaskGroup.objects.get(game_id=P.POROSHKI_GAME_ID).task_group)
        lines, ready = poroshok_lines(task)
        self.assertTrue(ready)
        self.assertIn('Источник: https://poetory.ru/content/1', lines)
        task.tags = {**task.tags, P.SOURCE_TAG: ''}
        lines, ready = poroshok_lines(task)
        self.assertFalse(ready)
        self.assertIn('⚠️ Чужой порошок без ссылки на источник.', lines)


class HubAbyssPairTests(SimpleTestCase):
    def test_odd_last_card_shares_a_row_with_the_abyss(self):
        from games.site.pages.hub.pages import ABYSS_HALF_TEASER_SIZE, _pair_odd_daily_card_with_abyss

        cards = [{'id': 'a'}, {'id': 'b'}, {'id': 'advent', 'wide': True}]
        groups, abyss = _pair_odd_daily_card_with_abyss(
            {'daily_hub_grid_cards': cards}, {'show_abyss': True, 'abyss_teaser': list(range(5))},
        )
        self.assertEqual([c['id'] for c in groups['daily_hub_grid_cards']], ['a', 'b'])
        self.assertEqual(groups['daily_hub_abyss_pair_card'], {'id': 'advent', 'wide': False})
        self.assertTrue(abyss['abyss_half'])
        # Best picks come first, the newest last: the half card keeps 1 best + 3 newest.
        self.assertEqual(abyss['abyss_teaser'], [1, 2, 3, 4])
        self.assertEqual(len(abyss['abyss_teaser']), ABYSS_HALF_TEASER_SIZE)
        # The card dicts are not changed for the other hub blocks.
        self.assertTrue(cards[-1]['wide'])

    def test_without_the_abyss_or_with_an_even_count_nothing_moves(self):
        from games.site.pages.hub.pages import _pair_odd_daily_card_with_abyss

        odd = {'daily_hub_grid_cards': [{'id': 'a'}, {'id': 'b'}, {'id': 'c', 'wide': True}]}
        self.assertEqual(_pair_odd_daily_card_with_abyss(odd, {'show_abyss': False})[0], odd)
        even = {'daily_hub_grid_cards': [{'id': 'a'}, {'id': 'b'}]}
        self.assertEqual(_pair_odd_daily_card_with_abyss(even, {'show_abyss': True})[0], even)


class AnswerSuggestionTests(TestCase):
    def setUp(self):
        _poroshki_game()
        item = console_for(P.POROSHKI_GAME_ID).create(at_number=1, fields=EXTERNAL)
        self.task = Task.objects.get(task_group_id=item['task_group_id'])
        self.player = _user('suggester')
        self.client = Client()
        self.client.force_login(self.player)

    def _send(self, client, text):
        return client.post('/send_attempt/{}/'.format(self.task.pk), {'text': text, 'game_id': 'poroshki'})

    def _suggest(self, client, text, comment=''):
        page = client.get('/poroshki/1/').content.decode()
        marker = 'name="gameplay_context" value="'
        start = page.index(marker) + len(marker)
        token = page[start:page.index('"', start)]
        return client.post(
            '/answer-suggestions/{}/'.format(self.task.pk),
            data=json.dumps({'text': text, 'comment': comment, 'gameplay_context': token}),
            content_type='application/json',
        ).json()

    def test_only_after_solving_and_not_an_accepted_answer(self):
        from unittest.mock import patch

        self._send(self.client, 'ускакал')
        self.assertEqual(self._suggest(self.client, 'ускакал')['error'], 'Предложить свой вариант можно после решения')
        self._send(self.client, 'устал')
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'Ваша концовка тоже подходит?')
        self.assertEqual(self._suggest(self.client, 'У-стал')['error'], 'Такой ответ уже принимается')
        with patch('games.ops.telegram.bot.answer_suggestions.send_admin_suggestion') as send, \
                self.captureOnCommitCallbacks(execute=True):
            result = self._suggest(self.client, 'ускакал', comment='тоже рифма')
        self.assertTrue(result['ok'])
        send.assert_called_once()
        self.assertEqual(self._suggest(self.client, 'ускакал')['error'], 'Вы уже предложили этот вариант')

    def test_accept_from_admin_chat_adds_the_answer_and_rechecks(self):
        from unittest.mock import patch

        from games.gameplay.answer_suggestion_models import AnswerSuggestion
        from games.models import Attempt
        from games.ops.telegram.bot.callbacks import handle_callback_query

        other = Client()
        other_user = _user('other_player')
        other.force_login(other_user)
        self._send(other, 'ускакал')
        self._send(self.client, 'устал')
        with patch('games.ops.telegram.bot.answer_suggestions.send_admin_suggestion'), \
                self.captureOnCommitCallbacks(execute=True):
            self._suggest(self.client, 'ускакал')
        suggestion = AnswerSuggestion.objects.get()
        callback = {'id': 'cb', 'message': {'message_id': 9, 'chat': {'id': -1}}}
        with patch('games.ops.telegram.transport.api.answer_callback_query'), \
                patch('games.ops.telegram.transport.api.edit_message_reply_markup') as edit:
            handle_callback_query(dict(callback, data='answersug:accept:{}'.format(suggestion.pk)))
            confirm = edit.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]
            self.assertEqual(confirm['callback_data'], 'answersug:acceptok:{}'.format(suggestion.pk))
            with self.captureOnCommitCallbacks(execute=True):
                handle_callback_query(dict(callback, data=confirm['callback_data']))
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, AnswerSuggestion.STATUS_ACCEPTED)
        self.task.refresh_from_db()
        self.assertEqual(self.task.checker_data.split('\n')[-1], 'ускакал')
        # The other player's earlier «ускакал» counts now.
        self.assertTrue(Attempt.manager.filter(task=self.task, user=other_user, text='ускакал', status='Ok').exists())
        self.assertContains(self.client.get('/poroshki/1/'), 'Также принимаются: ускакал')
        from games.notifications.models import Notification

        self.assertTrue(Notification.objects.filter(user=self.player, kind='answer.suggestion_decided').exists())

    def test_admin_message_names_the_poroshok_and_the_variant(self):
        from games.gameplay.answer_suggestion_models import AnswerSuggestion, AnswerSuggestionVote
        from games.ops.telegram.bot.answer_suggestions import format_message

        suggestion = AnswerSuggestion.objects.create(task=self.task, text='ускакал', key='ускакал')
        AnswerSuggestionVote.objects.create(suggestion=suggestion, user=self.player, comment='тоже <рифма>')
        text = format_message(suggestion)
        self.assertIn('Порошок №1', text)
        self.assertIn('<i>и каждый вечер был привал</i>', text)
        self.assertIn('Ответ автора: <b>устал</b>', text)
        self.assertIn('Предлагают: <b>ускакал</b>', text)
        self.assertIn('тоже &lt;рифма&gt;', text)


SPLIT_LINES = 'учитель в класс заходит утром\nкладёт на стол большой журнал\nу нас сегодня тут'
SPLIT = {**EXTERNAL, 'lines': SPLIT_LINES, 'answer': 'биоло / гия'}


class SplitAnswerTextTests(SimpleTestCase):
    """Ответ начинается в третьей строке: «…сегодня тут биоло / гия»."""

    def test_parts(self):
        self.assertEqual(P.answer_parts('биоло / гия'), P.AnswerParts('биоло', 'гия', True, False))
        self.assertEqual(P.answer_parts('-оло/гия'), P.AnswerParts('оло', 'гия', True, True))
        self.assertEqual(P.answer_parts('кое-как'), P.AnswerParts('', 'кое-как', False, False))
        self.assertEqual(P.gap_syllables('биоло / гия'), 3)
        self.assertEqual(P.gap_syllables('my / love'), 0)

    def test_what_is_wrong(self):
        def error(answer, like='', check=True):
            return P.split_answer_error(answer, syllable_check=check, like=like)

        for good in ('врачи', 'биоло / гия', 'my / love'):
            self.assertIsNone(error(good))
        self.assertIn('конец третьей', error('/ гия'))
        self.assertIn('последнюю', error('биоло /'))
        self.assertIn('одна косая', error('а / б / в'))
        self.assertIn('гласных 1', error('биологи / я'))
        self.assertIsNone(error('биологи / я', check=False))
        # Другой ответ должен пройти ту же проверку слогов на странице.
        self.assertIsNone(error('словоэ / гия', like='биоло / гия', check=False))
        self.assertIn('с косой чертой', error('биология', like='биоло / гия'))
        self.assertIn('не нужна', error('ор / ал', like='врачи'))
        self.assertIn('в главном ответе 3', error('био / гия', like='биоло / гия'))

    def test_shown_lines_hints_and_cells(self):
        lines = SPLIT_LINES.split('\n')
        self.assertEqual(P.shown_lines(lines, 'биоло / гия')[-1], 'у нас сегодня тут …')
        self.assertEqual(P.shown_lines([*lines[:2], 'тут би'], '-оло / гия')[-1], 'тут би…')
        self.assertEqual(P.shown_lines(lines, 'врачи'), lines)
        self.assertEqual(P.letters_hint_text('биоло / гия'), 'в третьей строке 5 букв, в последней 3 буквы')
        self.assertEqual(P.mask_format('-оло / гия'), '### / ###')
        self.assertTrue(P._fits_mask('биоло / гия', 'биоло / гия'))
        self.assertFalse(P._fits_mask('биология', 'биоло / гия'))

    def test_line_size_counts_the_hidden_end(self):
        lines = SPLIT_LINES.split('\n')
        self.assertEqual(P.form_notes(lines, 'биоло / гия'), [])
        self.assertEqual(P.form_notes([*lines[:2], lines[2] + ' би'], '-оло / гия'), [])
        self.assertEqual(P.gap_note(lines, 'биоло / гия'), 'Третья строка: 6 + 3 = 9 слогов')
        self.assertEqual(P.gap_note(lines, 'гия'), '')
        html = P.solved_poem_html(lines, 'биоло / гия')
        self.assertIn('тут <span class="poroshok__line--answer">биоло</span></p>', html)
        self.assertIn('poroshok__line--answer">гия</p>', html)


class SplitAnswerPlayTests(TestCase):
    def setUp(self):
        _poroshki_game()
        item = console_for(P.POROSHKI_GAME_ID).create(at_number=1, fields=SPLIT)
        self.task = Task.objects.get(task_group_id=item['task_group_id'])
        self.link_id = item['link_id']
        self.client = Client()
        self.client.force_login(_user('split_player'))

    def _send(self, text):
        return self.client.post(
            '/send_attempt/{}/'.format(self.task.pk), {'text': text, 'game_id': 'poroshki'}).json()['attempt_status']

    def test_two_fields_and_no_answer_before_solving(self):
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, '<span class="poroshok__gap-text">у нас сегодня тут</span>')
        self.assertContains(page, 'data-poroshok-part="head" data-poroshok-vowels="3"')
        self.assertContains(page, 'data-poroshok-part="tail"')
        self.assertNotContains(page, 'биоло')
        self.assertIn('сегодня тут …', self.task.text)
        self.assertNotIn('биоло', self.task.text)
        self.assertEqual(console_for(P.POROSHKI_GAME_ID).detail(self.link_id)['fields']['answer'], 'биоло / гия')

    def test_any_break_inside_the_word_is_right(self):
        self.assertNotEqual(self._send('биоло / мия'), 'Ok')
        self.assertEqual(self._send('Биолог / ия'), 'Ok')
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'у нас сегодня тут <span class="poroshok__line--answer">биоло</span>')
        self.assertContains(page, 'poroshok__line poroshok__line--answer">гия<')
        import html as html_lib

        text = page.content.decode()
        start = text.index('data-share-card="') + len('data-share-card="')
        payload = json.loads(html_lib.unescape(text[start:text.index('"', start)]))
        self.assertEqual(payload['lines'][2], 'у нас сегодня тут …')
        self.assertNotIn('биоло', json.dumps(payload, ensure_ascii=False))

    def test_hints_talk_about_both_lines(self):
        self.assertContains(self.client.get('/poroshki/1/'), 'Сколько букв в обеих строках')
        for number in ('1', '2', '902'):
            self.client.post(
                '/send_hint_attempt/{}/'.format(self.task.pk), {'hint_number': number, 'game_id': 'poroshki'})
        page = self.client.get('/poroshki/1/')
        self.assertContains(page, 'В третьей строке 5 букв, в последней 3 буквы: ')
        self.assertContains(page, 'data-answer-format="##### / ###" data-answer-script="cyrillic" data-answer-letters="БИ"')

    def test_caption_shows_the_gap(self):
        from games.ops.telegram.channels import poroshki

        caption = poroshki.build_caption(poroshki.resolve_poroshok_by_number(1))
        self.assertIn('у нас сегодня тут …\n…</i>', caption)
        self.assertNotIn('биоло', caption)

    def test_console_refuses_a_wrong_last_line(self):
        with self.assertRaisesMessage(SimpleDailyError, 'В последней строке «я» гласных 1'):
            console_for(P.POROSHKI_GAME_ID).create(at_number=2, fields={**SPLIT, 'answer': 'биологи / я'})
