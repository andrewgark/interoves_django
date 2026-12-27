from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from PIL import Image

from games.daily.page.share.card import (
    CARD_HEIGHT,
    CARD_WIDTH,
    HEADLINE_SOLVED_IN,
    KIND_ADVENT,
    KIND_ALPHABETTY,
    KIND_CENSORLY,
    KIND_CRYPTIC,
    KIND_LADDER,
    KIND_POROSHKI,
    KIND_SALAD,
    build_advent_share_payload,
    build_alphabetty_share_payload,
    build_censorly_share_payload,
    build_cryptic_share_payload,
    build_ladder_share_payload,
    build_salad_share_payload,
    dumps_payload,
    format_share_date,
    synthetic_preview_payloads,
)
from games.puzzles.raddle.engine import default_raddle_state, parse_raddle_data
from games.puzzles.salad.rules import default_state as salad_default_state
from games.tests.test_raddle import PARIS_LADDER


def _png_bytes(width=CARD_WIDTH, height=CARD_HEIGHT, color=(30, 80, 50)):
    image = Image.new('RGB', (width, height), color)
    buf = BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()


def _paris_payload(**kwargs):
    parsed = parse_raddle_data(type('T', (), {
        'task_type': 'raddle',
        'checker_data': __import__('json').dumps(PARIS_LADDER, ensure_ascii=False),
        'answer': '',
    })())
    n = parsed['n_words']
    state = default_raddle_state(n)
    state['solved_indices'] = list(range(n))
    defaults = dict(
        parsed=parsed,
        state=state,
        number=46,
        date_value=date(2026, 9, 3),
        elapsed_seconds=272,
        locale='ru',
    )
    defaults.update(kwargs)
    return build_ladder_share_payload(**defaults)


class DailyShareCardPayloadTests(SimpleTestCase):
    def test_ladder_payload_is_structured_and_has_no_answers(self):
        payload = _paris_payload()
        blob = dumps_payload(payload)
        self.assertEqual(payload['kind'], KIND_LADDER)
        self.assertEqual(payload['title'], 'Лесенка #46')
        self.assertEqual(payload['headline'], 'Лесенка #46 решена за 4:32')
        self.assertEqual(payload['date_label'], '3 сентября 2026')
        self.assertIn('steps', payload)
        self.assertGreater(len(payload['steps']), 2)
        self.assertEqual(payload['steps'][0].get('label'), 'ПАРИЖ')
        self.assertEqual(payload['steps'][-1].get('label'), 'ДАКАР')
        self.assertNotIn('label', payload['steps'][1])
        self.assertIn('ПАРИЖ', blob)
        self.assertIn('ДАКАР', blob)
        self.assertNotIn('МОСКВА', blob)
        self.assertNotIn('words', payload)
        self.assertEqual(payload['steps'][0]['state'], 'given')
        self.assertEqual(payload['steps'][-1]['state'], 'given')
        self.assertTrue(all(step['state'] == 'green' for step in payload['steps'][1:-1]))

    def test_ladder_imperfect_uses_assist_states_not_emoji(self):
        import json

        parsed = parse_raddle_data(type('T', (), {
            'task_type': 'raddle',
            'checker_data': json.dumps(PARIS_LADDER, ensure_ascii=False),
            'answer': '',
        })())
        state = default_raddle_state(parsed['n_words'])
        state['solved_indices'] = list(range(parsed['n_words']))
        state['assist_tier'] = {'2': 1, '4': 2}
        payload = build_ladder_share_payload(
            parsed=parsed,
            state=state,
            number=46,
            elapsed_seconds=500,
            locale='ru',
        )
        states = [step['state'] for step in payload['steps']]
        self.assertIn('yellow', states)
        self.assertIn('red', states)
        self.assertGreater(payload['hint_count'], 0)
        self.assertIn('подсказ', payload['stats_line'])
        self.assertNotIn('🟩', dumps_payload(payload))

    def test_salad_payload_includes_public_grid_but_not_words(self):
        words = ['МОСКВА', 'ПАРИЖ', 'РИМ']
        state = salad_default_state()
        state['solved_indices'] = [0, 1, 2]
        state['hint_counts'] = {1: 2}
        grid = list('АБВГДЕЖЗИЙКЛМНОП')
        payload = build_salad_share_payload(
            words=words,
            state=state,
            number=23,
            date_value=date(2026, 9, 3),
            elapsed_seconds=377,
            locale='ru',
            grid=grid,
        )
        blob = dumps_payload(payload)
        self.assertEqual(payload['kind'], KIND_SALAD)
        self.assertEqual(payload['word_count'], 3)
        self.assertEqual(payload['hint_total'], 2)
        self.assertEqual(payload['headline'], 'Салатик #23 решён за 6:17')
        self.assertEqual(payload['grid'], grid)
        self.assertNotIn('МОСКВА', blob)
        self.assertNotIn('ПАРИЖ', blob)
        self.assertNotIn('words', payload)

    def test_alphabetty_payload_does_not_include_secret(self):
        payload = build_alphabetty_share_payload(
            number=31,
            date_value=date(2026, 9, 3),
            elapsed_seconds=128,
            attempts=6,
            hints=1,
            locale='ru',
        )
        blob = dumps_payload(payload)
        self.assertEqual(payload['kind'], KIND_ALPHABETTY)
        self.assertEqual(payload['headline'], 'Алфавитка #31 решена за 2:08')
        self.assertEqual(payload['attempts'], 6)
        self.assertEqual(payload['attempts_word'], 'попыток')
        self.assertIn('подсказ', payload['stats_line'])
        self.assertNotIn('попыт', payload['stats_line'])
        self.assertNotIn('secret', payload)
        self.assertNotIn('загад', blob.lower())

    def test_locales_ru_and_en(self):
        ru = build_alphabetty_share_payload(
            number=1, elapsed_seconds=70, attempts=1, hints=0, locale='ru',
        )
        en = build_alphabetty_share_payload(
            number=1, elapsed_seconds=70, attempts=1, hints=0, locale='en',
        )
        self.assertEqual(ru['locale'], 'ru')
        self.assertEqual(en['locale'], 'en')
        self.assertIn('Алфавитка', ru['title'])
        self.assertIn('Alphabetty', en['title'])
        self.assertEqual(ru['headline'], 'Алфавитка #1 решена за 1:10')
        self.assertEqual(en['headline'], 'Alphabetty #1 solved in 1:10')
        self.assertEqual(ru['attempts_word'], 'попытка')
        self.assertEqual(en['attempts_word'], 'try')
        self.assertIn('без подсказок', ru['stats_line'])
        self.assertIn('no hints', en['stats_line'])
        self.assertEqual(format_share_date(date(2026, 9, 3), 'en'), 'September 3, 2026')

    def test_long_strings_stay_in_payload(self):
        payload = build_alphabetty_share_payload(
            number='999999',
            date_value=date(2026, 9, 3),
            elapsed_seconds=12 * 3600 + 4,
            attempts=12345,
            hints=0,
            locale='en',
        )
        self.assertIn('Alphabetty #999999', payload['title'])
        self.assertEqual(payload['headline'], 'Alphabetty #999999 solved in 12:00:04')
        self.assertEqual(payload['attempts'], 12345)
        self.assertEqual(payload['attempts_word'], 'tries')
        self.assertIn('no hints', payload['stats_line'])
        self.assertNotIn('tries', payload['stats_line'])

    def test_attempts_word_follows_russian_plural(self):
        cases = (
            (1, 'попытка'),
            (2, 'попытки'),
            (4, 'попытки'),
            (5, 'попыток'),
            (11, 'попыток'),
            (21, 'попытка'),
            (22, 'попытки'),
        )
        for count, word in cases:
            payload = build_alphabetty_share_payload(
                number=1, elapsed_seconds=70, attempts=count, hints=0, locale='ru',
            )
            self.assertEqual(payload['attempts_word'], word, msg=count)

    def test_solved_in_headline_agrees_with_game_name(self):
        payload = build_ladder_share_payload(
            parsed=parse_raddle_data(type('T', (), {
                'task_type': 'raddle',
                'checker_data': __import__('json').dumps(PARIS_LADDER, ensure_ascii=False),
                'answer': '',
            })()),
            number=1,
            elapsed_seconds=272,
            locale='ru',
            headline_style=HEADLINE_SOLVED_IN,
        )
        self.assertEqual(payload['headline'], 'Лесенка #1 решена за 4:32')

    def test_ladder_payload_accepts_project_share_title(self):
        payload = _paris_payload(
            number=3,
            share_title='Лесенка 171.3.3',
            elapsed_seconds=272,
        )
        self.assertEqual(payload['title'], 'Лесенка 171.3.3')
        self.assertEqual(payload['headline'], 'Лесенка 171.3.3 решена за 4:32')

    def test_ladder_payload_includes_author_and_intro(self):
        payload = _paris_payload(
            author='<b>Анна</b>',
            intro='<p>От Парижа до Дакара.</p>',
        )
        self.assertEqual(payload['author'], 'Анна')
        self.assertEqual(payload['intro'], 'От Парижа до Дакара.')

    def test_salad_payload_includes_theme_and_author(self):
        payload = build_salad_share_payload(
            words=['МОСКВА'],
            state=salad_default_state(),
            number=23,
            theme='Тема: Города России',
            author='<i>Иван</i>',
            grid=list('АБВГДЕЖЗИЙКЛМНОП'),
        )
        self.assertEqual(payload['theme'], 'Города России')
        self.assertEqual(payload['author'], 'Иван')

    def test_synthetic_preview_payloads_are_marked(self):
        items = synthetic_preview_payloads()
        self.assertGreaterEqual(len(items), 6)
        kinds = {item['kind'] for item in items}
        self.assertEqual(kinds, {
            KIND_LADDER, KIND_SALAD, KIND_ALPHABETTY, KIND_CENSORLY, KIND_CRYPTIC, KIND_POROSHKI, KIND_ADVENT,
        })
        locales = {item['locale'] for item in items}
        self.assertEqual(locales, {'ru', 'en'})
        self.assertTrue(all(item.get('synthetic') for item in items))

    def test_censorly_payload_keeps_masks_not_words(self):
        payload = build_censorly_share_payload(
            number=12,
            date_value=date(2026, 10, 1),
            elapsed_seconds=214,
            attempts=8,
            hints=1,
            article_title_runs=[
                {'kind': 'mask', 'length': 5, 'title': True, 'text': 'Париж'},
            ],
            article_lead_runs=[
                {'kind': 'mask', 'length': 7, 'ending': 'ица', 'title': True},
                {'kind': 'text', 'text': ' и '},
                {'kind': 'mask', 'length': 5, 'surface': 'город'},
            ],
            locale='ru',
        )
        blob = dumps_payload(payload)
        self.assertEqual(payload['kind'], KIND_CENSORLY)
        self.assertEqual(payload['headline'], 'Цензурка #12 решена за 3:34')
        self.assertEqual(payload['article_title_runs'][0], {
            'kind': 'mask', 'length': 5, 'title': True,
        })
        self.assertEqual(payload['article_lead_runs'][1]['text'], ' и ')
        self.assertNotIn('Париж', blob)
        self.assertNotIn('город', blob)
        self.assertNotIn('article_title', payload)
        self.assertIn('8 попыток', payload['stats_line'])
        self.assertIn('подсказ', payload['stats_line'])
        self.assertEqual(payload['filename'], 'interoves-censorly-12.png')
        self.assertEqual(payload['brand'], 'interoves.com/censorly/12')

    def test_cryptic_payload_has_clue_and_cells_not_answer(self):
        payload = build_cryptic_share_payload(
            number=14,
            date_value=date(2026, 11, 27),
            elapsed_seconds=3,
            attempts=3,
            hints=0,
            hint_total=2,
            clue='Спор внутри центра Сколково',
            enumeration='2-3',
            locale='ru',
            play_path='cryptic/14',
        )
        self.assertEqual(payload['kind'], KIND_CRYPTIC)
        self.assertEqual(payload['headline'], 'Криптик №14 решён за 0:03')
        # Like the text result: hints only when taken.
        self.assertEqual(payload['stats_line'], '3 попытки')
        hinted = build_cryptic_share_payload(number=14, attempts=2, hints=1, hint_total=2, clue='x', enumeration='5')
        self.assertEqual(hinted['stats_line'], '2 попытки, 1 подсказка')
        self.assertEqual(payload['answer_groups'], [[2, '-'], [3, '']])
        self.assertEqual(payload['clue'], 'Спор внутри центра Сколково')
        self.assertEqual(payload['brand'], 'interoves.com/cryptic/14')
        self.assertNotIn('ссора', dumps_payload(payload).lower())
        no_hints = build_cryptic_share_payload(number=1, attempts=1, clue='x', enumeration='5, 4')
        self.assertEqual(no_hints['stats_line'], '1 попытка')
        self.assertEqual(no_hints['answer_groups'], [[5, ' '], [4, '']])

    def test_advent_payload_counts_attempts(self):
        payload = build_advent_share_payload(
            title='New Year Hunt', number=3, elapsed_seconds=125, attempts=4, play_path='advent/3',
        )
        self.assertEqual(payload['kind'], KIND_ADVENT)
        self.assertEqual(payload['headline'], 'New Year Hunt №3 решено за 2:05')
        self.assertEqual((payload['attempts'], payload['attempts_word']), (4, 'попытки'))
        self.assertEqual(payload['brand'], 'interoves.com/advent/3')

    def test_brand_is_the_task_link(self):
        from types import SimpleNamespace

        from games.daily.page.share.card import card_brand, ladder_result_path

        ladder = _paris_payload()
        self.assertEqual(ladder['brand'], 'interoves.com/ladder/46')
        salad = build_salad_share_payload(
            words=['МОСКВА'],
            state=salad_default_state(),
            number=23,
            grid=list('АБВГДЕЖЗИЙКЛМНОП'),
        )
        self.assertEqual(salad['brand'], 'interoves.com/salad/23')
        hashed = build_alphabetty_share_payload(
            number=7,
            elapsed_seconds=40,
            attempts=3,
            hints=0,
            play_path='/alphabetty/f639303b80c3ec03/',
            brand_host='interoves.com:443',
        )
        self.assertEqual(hashed['brand'], 'interoves.com/alphabetty/f639303b80c3ec03')
        self.assertEqual(
            ladder_result_path(
                SimpleNamespace(id='desyatka'),
                '4',
                SimpleNamespace(number='2'),
            ),
            'games/desyatka/4/2',
        )
        self.assertEqual(
            card_brand('ladder', '4', host='interoves.com', play_path='games/desyatka/4/2'),
            'interoves.com/games/desyatka/4/2',
        )

    def test_same_inputs_are_deterministic(self):
        a = build_alphabetty_share_payload(number=7, elapsed_seconds=40, attempts=3, hints=0)
        b = build_alphabetty_share_payload(number=7, elapsed_seconds=40, attempts=3, hints=0)
        self.assertEqual(dumps_payload(a), dumps_payload(b))


@override_settings(
    TELEGRAM_BOT_TOKEN='test-token-secret',
    TELEGRAM_ADMIN_CHAT_ID='12345',
)
class DailySharePreviewCommandTests(SimpleTestCase):
    def test_preview_uses_shared_renderer_and_sends_png_bytes(self):
        sent = []

        def fake_render(payload):
            return _png_bytes()

        def fake_send(png, *, filename, caption):
            sent.append((png, filename, caption))
            self.assertTrue(png.startswith(b'\x89PNG'))
            self.assertNotIn('/', filename)
            return {'message_id': len(sent)}

        from games.ops.telegram.images.share import preview_daily_share_cards

        ok, message = preview_daily_share_cards(
            include_social=False,
            render_fn=fake_render,
            send_fn=fake_send,
            intro_fn=lambda text: True,
        )
        self.assertTrue(ok)
        self.assertGreaterEqual(len(sent), 6)
        self.assertNotIn('test-token-secret', message)
        self.assertTrue(all(item[0].startswith(b'\x89PNG') for item in sent))

    def test_telegram_failure_is_explicit_and_redacts_token(self):
        def fake_render(payload):
            return _png_bytes()

        def fake_send(png, *, filename, caption):
            raise RuntimeError('https://api.telegram.org/bottest-token-secret/sendPhoto boom')

        from games.ops.telegram.images.share import preview_daily_share_cards

        ok, message = preview_daily_share_cards(
            include_social=False,
            render_fn=fake_render,
            send_fn=fake_send,
            intro_fn=lambda text: True,
        )
        self.assertFalse(ok)
        self.assertIn('Preview failed', message)
        self.assertNotIn('test-token-secret', message)
        self.assertIn('[redacted]', message)

    def test_missing_admin_config(self):
        from games.ops.telegram.images.share import preview_daily_share_cards

        with override_settings(TELEGRAM_BOT_TOKEN='', TELEGRAM_ADMIN_CHAT_ID=''):
            ok, message = preview_daily_share_cards()
        self.assertFalse(ok)
        self.assertIn('not configured', message)

    def test_management_command_reports_success(self):
        with patch(
            'games.management.commands.preview_daily_share_cards.preview_daily_share_cards',
            return_value=(True, 'Sent 6 share cards'),
        ):
            call_command('preview_daily_share_cards', '--skip-social')

    def test_management_command_raises_on_failure(self):
        with patch(
            'games.management.commands.preview_daily_share_cards.preview_daily_share_cards',
            return_value=(False, 'Preview failed: nope'),
        ):
            with self.assertRaises(CommandError):
                call_command('preview_daily_share_cards')
