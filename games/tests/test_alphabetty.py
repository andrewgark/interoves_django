"""Алфавитка: словари, префиксы, daily, support buffer, guess API."""

from __future__ import annotations

import json
from unittest.mock import patch

from allauth.socialaccount.models import SocialApp
from django.contrib.auth.models import User
from django.contrib.sites.models import Site
from django.test import Client, TestCase

from games.club.offers.alphabetty import (
    accept_offer as accept_alphabetty_offer,
    reset_all_alphabetty_progress,
)
from games.console.games.alphabetty import (
    AlphabettySupportError,
    delete_alphabetty,
    ensure_future_buffer,
    forbid_alphabetty,
    generate_more,
    list_alphabetty_rows,
    reorder_alphabetty,
    scheduled_words,
    set_publish_start,
    update_alphabetty,
)
from games.console.people.banned import banned_word_set
from games.daily.catalog.alphabetty import (
    ALPHABETTY_GAME_ID,
    ALPHABETTY_PUBLISH_START_TAG,
)
from games.identity.merge.anon_steps import _solved_count
from games.models import (
    AlphabettyDictSuggestion,
    Attempt,
    ChainTaskState,
    CheckerType,
    Game,
    GameTaskGroup,
    HTMLPage,
    Like,
    PlayerStartedGame,
    Profile,
    Project,
    Task,
    TaskGroup,
)
from games.ops.analytics.identity import attach_anon_cookie
from games.puzzles.alphabetty.core import (
    build_prefix_level,
    compare_words,
    guess_status,
    is_valid_guess,
    known_prefix,
    normalize_word,
    pick_answer_words,
)
from games.puzzles.alphabetty.dicts import get_answer_pool, invalidate_approved_extras
from games.puzzles.alphabetty.play import (
    apply_guess,
    build_share_lines,
    format_elapsed,
    format_hints_label,
    get_play_state,
    public_payload,
    ru_attempt_word,
)
from games.puzzles.alphabetty.suggestions import (
    approve_suggestions,
    approve_suggestions_for_answer,
    reject_suggestions,
    suggest_word,
)
from games.results.snapshots.snapshot import build_results_snapshot_payload

_FAKE_WORD = 'БЛЯМБУРГЕТОНИК'


class AlphabettyCoreTests(TestCase):
    def test_normalize_and_compare(self):
        self.assertEqual(normalize_word('  ёлка '), 'ЕЛКА')
        self.assertEqual(normalize_word('ЁЖ'), normalize_word('ЕЖ'))
        self.assertEqual(guess_status('арбуз', 'яблоко'), 'earlier')
        self.assertEqual(guess_status('яблоко', 'арбуз'), 'later')
        self.assertEqual(guess_status('слово', 'слово'), 'correct')
        self.assertEqual(compare_words('ЕЛКА', 'ЁЛКА'), 0)
        self.assertEqual(guess_status('ёлка', 'елка'), 'correct')

    def test_solved_count_prefers_alphabetty_progress(self):
        import json
        empty = json.dumps({'guesses': [], 'won': False})
        progress = json.dumps({'guesses': ['ГОД', 'ЯБЛОКО'], 'won': False})
        won = json.dumps({'guesses': ['СЛОВО'], 'won': True})
        self.assertGreater(_solved_count(progress), _solved_count(empty))
        self.assertGreater(_solved_count(won), _solved_count(progress))

    def test_valid_dict_loaded(self):
        self.assertTrue(is_valid_guess('год'))
        self.assertFalse(is_valid_guess('asdfqwer'))
        # Полный словарь: глаголы / прилагательные / формы тоже валидны.
        self.assertTrue(is_valid_guess('бежать'))
        self.assertTrue(is_valid_guess('красивая'))
        self.assertTrue(is_valid_guess('хорошо'))
        # Имена собственные (фамилии, топонимы).
        self.assertTrue(is_valid_guess('абабков'))
        self.assertTrue(is_valid_guess('абдулино'))
        self.assertTrue(is_valid_guess('австралия'))

    def test_prefix_rimlyanin_risunok(self):
        rows = build_prefix_level('римлянин', 'рисунок')
        displays = [r['display'] for r in rows]
        self.assertEqual(displays, ['РИМ+', 'РИН', 'РИО', 'РИП', 'РИР', 'РИС+'])
        self.assertTrue(rows[0]['expandable'])
        self.assertTrue(rows[-1]['expandable'])

        expanded = build_prefix_level('римлянин', 'рисунок', expand_prefix='РИС')
        self.assertEqual(expanded[0]['display'], 'РИСА')
        self.assertEqual(expanded[-1]['display'], 'РИСУ+')
        self.assertTrue(expanded[-1]['expandable'])

    def test_prefix_exact_lo_still_expandable(self):
        """Точная нижняя граница (слово = узел) всё равно даёт +, т.к. есть расширения."""
        rows = build_prefix_level('РИМ', 'РИСУНОК')
        rim = next(r for r in rows if r['prefix'] == 'РИМ')
        self.assertTrue(rim['expandable'])
        self.assertEqual(rim['display'], 'РИМ+')

    def test_prefix_only_hi_excludes_exact_hi_letter(self):
        rows = build_prefix_level(None, 'Я')
        letters = [r['letter'] for r in rows]
        self.assertNotIn('Я', letters)
        self.assertEqual(letters[-1], 'Ю')

    def test_known_prefix_lcp_and_hints(self):
        self.assertEqual(known_prefix('римлянин', 'рисунок'), 'РИ')
        self.assertEqual(known_prefix('римлянин', 'рисунок', hint_prefix='РИН'), 'РИН')
        self.assertEqual(known_prefix(None, None, hint_prefix='СЛ'), 'СЛ')

    def test_known_prefix_uses_alphabet_edge_with_one_bound(self):
        self.assertEqual(known_prefix('ЯБЕДА', None), 'Я')
        self.assertEqual(known_prefix(None, 'АБАКАН'), 'А')
        self.assertEqual(known_prefix(None, 'ААА'), 'А')
        self.assertEqual(known_prefix('ЯЯЯ', None), 'ЯЯЯ')
        self.assertEqual(known_prefix('БАБКА', None), '')
        self.assertEqual(known_prefix(None, 'ЮБИЛЕЙ'), '')

    def test_known_prefix_includes_only_possible_adjacent_letter_branch(self):
        self.assertEqual(known_prefix('СКОРОСТЬ', 'СКОС'), 'СКОР')
        # Верхняя граница с продолжением оставляет допустимой и ветку СКОС…
        self.assertEqual(known_prefix('СКОРОСТЬ', 'СКОСА'), 'СКО')

    def test_public_payload_uses_forced_prefix_for_form_and_next_hint(self):
        payload = public_payload(
            {
                'guesses': ['СКОРОСТЬ', 'СКОС'],
                'won': False,
                'hint_prefix': '',
                'hints_taken': 0,
            },
            'СКОРПИОН',
        )

        self.assertEqual(payload['known_prefix'], 'СКОР')
        self.assertEqual(payload['next_hint_letter'], 5)

    def test_prefix_hint_only_known(self):
        rows = build_prefix_level(None, None, expand_prefix='РИ')
        self.assertTrue(rows)
        self.assertTrue(all(r['expandable'] for r in rows))
        self.assertEqual(rows[0]['prefix'], 'РИА')

    def test_pick_excludes(self):
        pool = pick_answer_words(3, exclude={'ГОД'}, rng=__import__('random').Random(0))
        self.assertEqual(len(pool), 3)
        self.assertNotIn('ГОД', pool)

    def test_share_formatting(self):
        self.assertEqual(format_elapsed(5564), '1ч 32м 44с')
        self.assertEqual(format_elapsed(124), '2м 4с')
        self.assertEqual(format_elapsed(9), '9с')
        self.assertEqual(ru_attempt_word(1), 'попытка')
        self.assertEqual(ru_attempt_word(3), 'попытки')
        self.assertEqual(ru_attempt_word(5), 'попыток')
        lines = build_share_lines(number=1, attempts=5, elapsed_seconds=5564, host='interoves.com')
        self.assertEqual(lines[0], '🔤 Алфавитка #1')
        self.assertEqual(lines[1], '🔄 5 попыток')
        self.assertEqual(lines[2], '⏱️ 1ч 32м 44с')
        self.assertEqual(lines[3], '🔗 interoves.com/alphabetty/1')
        lines_hints = build_share_lines(
            number=1, attempts=5, elapsed_seconds=5564, hints=3, host='interoves.com',
        )
        self.assertEqual(lines_hints[2], '💡💡💡 Взято 3 подсказки')
        hash_lines = build_share_lines(
            number='f639303b80c3ec03',
            attempts=3,
            elapsed_seconds=12,
            host='interoves.com',
            play_path='/alphabetty/f639303b80c3ec03/',
        )
        self.assertEqual(hash_lines[0], '🔤 Алфавитка #f639303b80c3ec03')
        self.assertEqual(hash_lines[3], '🔗 interoves.com/alphabetty/f639303b80c3ec03')
        self.assertEqual(format_hints_label(0), '')
        self.assertEqual(format_hints_label(1), '💡 Взята 1 подсказка')
        self.assertEqual(format_hints_label(2), '💡💡 Взято 2 подсказки')
        self.assertEqual(format_hints_label(5), '💡💡💡💡💡 Взято 5 подсказок')


def _ensure_login_modal_deps():
    Project.objects.get_or_create(pk='main', defaults={})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
    site, _ = Site.objects.get_or_create(id=1, defaults={'domain': 'testserver', 'name': 'test'})
    for provider, name in (('google', 'Google'), ('vk', 'VK'), ('yandex', 'Yandex')):
        app, created = SocialApp.objects.get_or_create(
            provider=provider,
            defaults={'name': name, 'client_id': 'test', 'secret': 'test'},
        )
        if created:
            app.sites.add(site)


def _ensure_alphabetty_game(**tag_overrides):
    Project.objects.get_or_create(id='sections')
    CheckerType.objects.get_or_create(id='alphabetty')
    tags = {ALPHABETTY_PUBLISH_START_TAG: '2026-08-01T00:00:00+03:00'}
    tags.update(tag_overrides)
    game, _ = Game.objects.update_or_create(
        id=ALPHABETTY_GAME_ID,
        defaults={
            'name': 'Алфавитка',
            'author': 'Interoves',
            'project_id': 'sections',
            'is_ready': True,
            'is_playable': True,
            'is_tournament': False,
            'requires_ticket': False,
            'tags': tags,
        },
    )
    # Чистый слот для теста: убрать seeded/предыдущие круги.
    GameTaskGroup.objects.filter(game=game).delete()
    return game


class AlphabettySupportTests(TestCase):
    def setUp(self):
        self.game = _ensure_alphabetty_game()

    def test_generate_and_buffer(self):
        result = generate_more(5)
        self.assertEqual(result['created_count'], 5)
        rows = list_alphabetty_rows()
        self.assertEqual(len(rows), 5)
        words = {r.word for r in rows}
        self.assertEqual(len(words), 5)

        future_before = sum(1 for r in rows if not r.is_published)
        buf = ensure_future_buffer(10)
        self.assertEqual(buf['added'], max(0, 10 - future_before))
        future_after = sum(1 for r in list_alphabetty_rows() if not r.is_published)
        self.assertGreaterEqual(future_after, min(10, future_before + buf['added']))

    def test_results_snapshot_excludes_future_round_columns(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        for number in ('1', '30'):
            task_group = TaskGroup.objects.create(label=f'snapshot_alphabetty_{number}')
            Task.objects.create(
                task_group=task_group,
                number='1',
                task_type='alphabetty',
                points=10,
                text='word',
            )
            GameTaskGroup.objects.create(
                game=self.game,
                task_group=task_group,
                number=number,
                name=f'#{number}',
            )

        now = datetime(2026, 8, 9, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        with patch('django.utils.timezone.now', return_value=now):
            payload = build_results_snapshot_payload(self.game, mode='general')

        self.assertEqual([group['number'] for group in payload['task_groups']], ['1'])

    def test_update_and_reorder_lock(self):
        # Старт в будущем — все слоты ещё не опубликованы, слово можно менять.
        set_publish_start('2099-01-01')
        generate_more(3)
        rows = list_alphabetty_rows()
        detail = update_alphabetty(rows[0].link_id, word='слово')
        self.assertEqual(detail['word'], 'СЛОВО')

        # Publish start in the past so №1 is published
        set_publish_start('2020-01-01')
        rows = list_alphabetty_rows()
        published = [r for r in rows if r.is_published]
        self.assertTrue(published)
        with self.assertRaises(AlphabettySupportError):
            update_alphabetty(published[0].link_id, word='год')
        # Try to move published out of prefix
        ids = [r.link_id for r in rows]
        bad_order = ids[1:] + ids[:1]
        with self.assertRaises(AlphabettySupportError):
            reorder_alphabetty(bad_order)

    def test_reorder_ignores_random_games(self):
        set_publish_start('2099-01-01')
        generate_more(3)
        from games.models import RandomAlphabettyGame

        random_tg = TaskGroup.objects.create(label='alphabetty:random:слово')
        RandomAlphabettyGame.objects.create(
            word='СЛОВО', share_hash='61b25ff3b17b6669', task_group=random_tg,
        )
        random_link = GameTaskGroup.objects.create(
            game=self.game,
            task_group=random_tg,
            number='61b25ff3b17b6669',
            name='Случайная алфавитка #61b25ff3b17b6669',
            share_hash='61b25ff3b17b6669',
        )
        ids = [r.link_id for r in list_alphabetty_rows()]
        self.assertNotIn(random_link.pk, ids)
        reorder_alphabetty(list(reversed(ids)))
        self.assertEqual([r.link_id for r in list_alphabetty_rows()], list(reversed(ids)))
        random_link.refresh_from_db()
        self.assertEqual(random_link.number, '61b25ff3b17b6669')
        self.assertEqual(random_link.name, 'Случайная алфавитка #61b25ff3b17b6669')

    def test_duplicate_word_rejected(self):
        generate_more(2)
        rows = list_alphabetty_rows()
        with self.assertRaises(AlphabettySupportError):
            update_alphabetty(rows[1].link_id, word=rows[0].word)

    def test_missing_publish_start_keeps_closed(self):
        from games.daily.catalog.alphabetty import is_alphabetty_number_published
        generate_more(2)
        self.game.tags = {}
        self.game.save(update_fields=['tags'])
        self.assertFalse(is_alphabetty_number_published(self.game, 1))

    def test_reset_progress_reconciles_actors_and_removes_attempts(self):
        from django.contrib.auth.models import User

        checker = CheckerType.objects.get(id='alphabetty')
        group = TaskGroup.objects.create(label='alphabetty:reset', checker=checker)
        task = Task.objects.create(
            task_group=group,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='СЛОВО',
            answer='СЛОВО',
        )
        GameTaskGroup.objects.create(game=self.game, task_group=group, number='1')
        user = User.objects.create_user(username='alphabetty-reset-user')
        Attempt.manager.create(
            task=task, game=self.game, user=user, text='СЛОВО', status='Ok', points=1,
        )
        ChainTaskState.objects.create(
            task=task,
            game=self.game,
            user=user,
            game_mode='general',
            state='{}',
        )

        with patch(
            'games.daily.completion.targeted_completion_reconciliation.reconcile_task_group_actors',
        ) as reconcile:
            stats = reset_all_alphabetty_progress(task=task, game_id=self.game.pk)

        self.assertEqual(stats['attempts'], 1)
        self.assertEqual(stats['chains'], 1)
        self.assertFalse(Attempt.manager.filter(task=task, game=self.game).exists())
        self.assertFalse(ChainTaskState.objects.filter(task=task, game=self.game).exists())
        reconcile.assert_called_once_with(
            game_id=self.game.pk,
            task_group_id=group.pk,
            actor_keys={(None, user.pk, None)},
        )

    def test_delete_and_forbid_future(self):
        set_publish_start('2099-01-01')
        generate_more(2)
        rows = list_alphabetty_rows()
        word = rows[0].word
        result = forbid_alphabetty(rows[0].link_id)
        self.assertEqual(len(result['rows']), 1)
        self.assertIn(word, {r['word'] for r in result['banned']})
        self.assertIn(word, scheduled_words())
        self.game.refresh_from_db()
        self.assertIn(word, banned_word_set(self.game))

        rows = list_alphabetty_rows()
        delete_alphabetty(rows[0].link_id)
        self.assertEqual(len(list_alphabetty_rows()), 0)
        self.game.refresh_from_db()
        self.assertIn(word, banned_word_set(self.game))


class AlphabettyPlayApiTests(TestCase):
    def setUp(self):
        self.game = _ensure_alphabetty_game(
            **{ALPHABETTY_PUBLISH_START_TAG: '2020-01-01T00:00:00+03:00'},
        )
        checker = CheckerType.objects.get(id='alphabetty')
        tg = TaskGroup.objects.create(label='alphabetty:1', checker=checker, points=10)
        self.task = Task.objects.create(
            task_group=tg,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='СЛОВО',
            answer='СЛОВО',
            points=10,
        )
        GameTaskGroup.objects.create(
            game=self.game, task_group=tg, number='1', name='Алфавитка #1',
        )
        self.client = Client()

    def _anon(self, key, client=None):
        attach_anon_cookie(client or self.client, key)

    def tearDown(self):
        # In-memory extras переживают rollback БД между тестами.
        invalidate_approved_extras()

    def test_progress_api_returns_rows(self):
        # Раньше 500: list от filter_published_* передавали в order_queryset_by_number.
        attach_anon_cookie(self.client, 'test-anon-alphabetty-progress')
        resp = self.client.get('/alphabetty/progress/')
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()['rows']
        self.assertIn('1', rows)
        self.assertEqual(rows['1']['n_solved'], 0)
        self.assertFalse(rows['1']['is_fully_solved'])

    def test_guess_flow(self):
        # earlier
        self._anon('testanon1')
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'год', 'anon_key': 'testanon1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='testanon1',
        )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['status'], 'earlier')
        self.assertIn('ГОД', data['earlier'])
        self.assertEqual([event['goal'] for event in data['analytics_events']], ['game_start'])
        self.assertEqual(PlayerStartedGame.objects.filter(anon_key='testanon1').count(), 1)

        # later
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'яблоко', 'anon_key': 'testanon1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='testanon1',
        )
        data = r.json()
        self.assertEqual(data['status'], 'later')
        self.assertEqual(data['bounds']['lo'], 'ГОД')
        self.assertEqual(data['bounds']['hi'], 'ЯБЛОКО')

        # A retry/racing second request returns the authoritative board so the
        # client can recover even when the first response was lost or delayed.
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'год', 'anon_key': 'testanon1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='testanon1',
        )
        duplicate = r.json()
        self.assertEqual(duplicate['status'], 'duplicate')
        self.assertEqual(duplicate['guesses'], ['ГОД', 'ЯБЛОКО'])
        self.assertEqual(duplicate['attempts'], 2)

        # invalid
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'qqqqqq', 'anon_key': 'testanon1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='testanon1',
        )
        self.assertEqual(r.json()['status'], 'invalid')

        # correct
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'слово', 'anon_key': 'testanon1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='testanon1',
        )
        data = r.json()
        self.assertEqual(data['status'], 'correct')
        self.assertTrue(data['won'])
        self.assertEqual(data['secret'], 'СЛОВО')
        self.assertTrue(data['replay_available'])
        from decimal import Decimal

        from games.models import Attempt
        ok = Attempt.manager.filter(
            task=self.task, anon_key='testanon1', status='Ok',
        ).first()
        self.assertIsNotNone(ok)
        self.assertEqual(ok.points, Decimal('10'))
        ai = Attempt.manager.get_attempts_info(
            team=None, task=self.task, mode='general',
            user=None, anon_key='testanon1', game=self.game,
        )
        self.assertEqual(ai.get_sum_hint_penalty(), 0)
        self.assertEqual(ai.get_result_points(), Decimal('10'))

    def test_invalid_guess_does_not_start_game(self):
        self._anon('invalid-anon')
        response = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'qqqqqq', 'anon_key': 'invalid-anon'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='invalid-anon',
        )

        self.assertEqual(response.json()['status'], 'invalid')
        self.assertFalse(PlayerStartedGame.objects.filter(anon_key='invalid-anon').exists())

    def test_hint_flow(self):
        self._anon('hintanon')
        r = self.client.post(
            '/alphabetty/1/hint/',
            data=json.dumps({'anon_key': 'hintanon'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='hintanon',
        )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['hint_prefix'], 'С')
        self.assertEqual(data['hints'], 1)
        self.assertNotIn('подсказк', data['meta_bar_html'])
        self.assertEqual(data['next_hint_letter'], 2)
        self.assertEqual([event['goal'] for event in data['analytics_events']], ['game_start'])
        self.assertEqual(PlayerStartedGame.objects.filter(anon_key='hintanon').count(), 1)

        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'слово', 'anon_key': 'hintanon'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='hintanon',
        )
        data = r.json()
        self.assertEqual(data['status'], 'correct')
        self.assertEqual(data['hints'], 1)
        self.assertIn('💡 Взята 1 подсказка', '\n'.join(data['share_lines']))
        from decimal import Decimal

        from games.models import Attempt
        ok = Attempt.manager.filter(
            task=self.task, anon_key='hintanon', status='Ok',
        ).first()
        self.assertIsNotNone(ok)
        self.assertEqual(ok.points, Decimal('10'))
        ai = Attempt.manager.get_attempts_info(
            team=None, task=self.task, mode='general',
            user=None, anon_key='hintanon', game=self.game,
        )
        self.assertEqual(ai.get_sum_hint_penalty(), 1)
        self.assertEqual(ai.get_result_points(), Decimal('9'))

    def test_hint_skips_letters_known_from_guesses(self):
        checker = CheckerType.objects.get(id='alphabetty')
        tg = TaskGroup.objects.create(label='alphabetty:psy', checker=checker, points=1)
        _task = Task.objects.create(
            task_group=tg,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='ПСИХОЛОГ',
            answer='ПСИХОЛОГ',
            points=1,
        )
        GameTaskGroup.objects.create(
            game=self.game, task_group=tg, number='9', name='Алфавитка #9',
        )
        anon = 'hint-skip'
        self._anon(anon)
        self.client.post(
            '/alphabetty/9/guess/',
            data=json.dumps({'word': 'псих', 'anon_key': anon}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON=anon,
        )
        self.client.post(
            '/alphabetty/9/guess/',
            data=json.dumps({'word': 'психотерапия', 'anon_key': anon}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON=anon,
        )
        r = self.client.post(
            '/alphabetty/9/hint/',
            data=json.dumps({'anon_key': anon}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON=anon,
        )
        data = r.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['known_prefix'], 'ПСИХО')
        self.assertEqual(data['next_hint_letter'], 6)
        self.assertEqual(data['hint_reveal']['position'], 5)
        self.assertEqual(data['hint_reveal']['letter'], 'О')
        self.assertEqual(data['hint_prefix'], 'ПСИХО')
        self.assertEqual(data['hints'], 1)

        r2 = self.client.post(
            '/alphabetty/9/hint/',
            data=json.dumps({'anon_key': anon}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON=anon,
        )
        data2 = r2.json()
        self.assertEqual(data2['status'], 'ok')
        self.assertEqual(data2['hint_reveal']['position'], 6)
        self.assertEqual(data2['hint_prefix'], 'ПСИХОЛ')
        self.assertEqual(data2['hints'], 2)

    def test_play_page_ok(self):
        _ensure_login_modal_deps()
        r = self.client.get('/alphabetty/1/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Алфавитка')
        self.assertContains(r, 'href="/alphabetty/1/results/"')
        self.assertContains(r, 'data-task-label="Алфавитка №1"')
        self.game.theme = 'Угадайте слово по алфавиту'
        self.game.save(update_fields=['theme'])
        r = self.client.get('/alphabetty/1/')
        self.assertEqual(r.status_code, 200)
        # Daily games use the compact date/navigation header rather than the
        # generic section heading component.
        html = r.content.decode('utf-8')
        self.assertIn('new-daily-game-header', html)
        self.assertIn('new-rules-trigger--compact', html)
        self.assertIn('Угадайте слово по алфавиту', html)
        # Votes stay in the task meta bar, next to the difficulty badge.
        meta_bar = html[html.index('new-taskcard__meta-bar'):html.index('new-taskcard__body')]
        self.assertIn('data-like-btn', meta_bar)

    def test_daily_play_url_keeps_its_number_or_share_hash(self):
        _ensure_login_modal_deps()
        link = GameTaskGroup.objects.get(game=self.game, task_group=self.task.task_group)

        numbered = self.client.get('/alphabetty/1/')
        self.assertEqual(numbered.status_code, 200)
        self.assertContains(numbered, 'data-guess-url="/alphabetty/1/guess/"')
        self.assertContains(numbered, 'href="/alphabetty/1/results/"')
        self.assertNotContains(numbered, 'data-offer-share-hash=')

        shared = self.client.get(f'/alphabetty/{link.share_hash}/')
        self.assertEqual(shared.status_code, 200)
        self.assertContains(
            shared,
            f'data-guess-url="/alphabetty/{link.share_hash}/guess/"',
        )
        self.assertContains(
            shared,
            f'href="/alphabetty/{link.share_hash}/results/"',
        )

    def test_hub_page_has_create_link(self):
        _ensure_login_modal_deps()
        from games.site.views.daily.common import _edition_publish_at
        with patch(
            'games.site.views.daily.common._edition_publish_at',
            wraps=_edition_publish_at,
        ) as publish_at:
            response = self.client.get('/alphabetty/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Создать свою Алфавитку')
        self.assertContains(response, 'href="/create_alphabetty/"')
        self.assertEqual(publish_at.call_count, 1)
        self.assertIn('live_next_transition_at', response.context)
        # The section page reloads at midnight; only puzzle pages show a notice.
        self.assertIsNone(response.context.get('live_next_transition_notice_url'))

    def test_play_page_offers_the_new_edition_instead_of_reloading(self):
        _ensure_login_modal_deps()
        response = self.client.get('/alphabetty/1/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['live_next_transition_notice_url'], '/alphabetty/last/')

    def test_hub_shows_attempts_and_elapsed_when_solved(self):
        _ensure_login_modal_deps()
        anon_key = 'test-anon-alphabetty-hub-time'
        attach_anon_cookie(self.client, anon_key)
        # The answer stays hidden until the day is solved.
        self.assertNotContains(self.client.get('/alphabetty/'), 'new-task__answer"')
        guess = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'слово', 'anon_key': anon_key}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON=anon_key,
        )
        self.assertEqual(guess.status_code, 200)
        self.assertTrue(guess.json().get('won'))
        response = self.client.get('/alphabetty/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '🔄 1 попытка')
        # Solved in one attempt without a running timer: the time is unknown.
        self.assertContains(response, '⏱️ —')
        self.assertContains(response, '<span class="new-task__answer">СЛОВО</span>', html=False)
        self.assertContains(response, 'data-hide-answers-toggle')

    def test_create_page_shows_offer_flow(self):
        user = User.objects.create_user('ab_creator', 'ab@example.com', 'x')
        Profile.objects.create(
            user=user,
            first_name='А',
            last_name='Б',
            telegram_handle='ab_creator',
            telegram_verified=True,
        )
        self.client.force_login(user)

        response = self.client.get('/create_alphabetty/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Создать свою Алфавитку')
        self.assertContains(response, 'предлагать сделать одной из ежедневных')
        self.assertContains(response, 'Предложить опубликовать')
        self.assertNotContains(response, 'отправлять Андрею')
        self.assertNotContains(response, 'Отправить Андрею')
        self.assertEqual(response.context['offers_json'], [])
        self.assertContains(response, 'alphabetty-offers-bootstrap')
        self.assertContains(response, 'Добавить Алфавитку')
        self.assertContains(response, 'offer_draft_autosave.js')
        self.assertContains(response, 'Автосохранение включено')
        self.assertNotContains(response, 'Номер раунда')

    def test_create_offer_update_and_send(self):
        user = User.objects.create_user('ab_submitter', 'ab2@example.com', 'x')
        Profile.objects.create(
            user=user,
            first_name='А',
            last_name='Б',
            telegram_handle='ab_submitter',
            telegram_verified=True,
        )
        self.client.force_login(user)

        create_response = self.client.post(
            '/create_alphabetty/create/',
            content_type='application/json',
            data='{}',
        )
        self.assertEqual(create_response.status_code, 200)
        offer = create_response.json()['offer']
        self.assertEqual(offer['status'], 'draft')
        self.assertTrue(offer['play_url'].startswith('/alphabetty/'))

        update_response = self.client.post(
            f"/create_alphabetty/{offer['id']}/",
            data=json.dumps({'word': _FAKE_WORD, 'comment': 'проверьте'}),
            content_type='application/json',
        )
        self.assertEqual(update_response.status_code, 200)
        updated = update_response.json()['offer']
        self.assertEqual(updated['word'], _FAKE_WORD)
        self.assertEqual(updated['comment'], 'проверьте')

        send_response = self.client.post(
            f"/create_alphabetty/{offer['id']}/send/",
            content_type='application/json',
            data='{}',
        )
        self.assertEqual(send_response.status_code, 200)
        sent = send_response.json()['offer']
        self.assertEqual(sent['status'], 'sent')
        self.assertEqual(sent['word'], _FAKE_WORD)

    def test_hash_page_public_for_draft_offer(self):
        user = User.objects.create_user('ab_owner', 'owner@example.com', 'x')
        Profile.objects.create(
            user=user,
            first_name='А',
            last_name='Б',
            telegram_handle='ab_owner',
            telegram_verified=True,
        )
        self.client.force_login(user)
        offer_id = self.client.post(
            '/create_alphabetty/create/',
            content_type='application/json',
            data='{}',
        ).json()['offer']['id']
        self.client.post(
            f'/create_alphabetty/{offer_id}/',
            content_type='application/json',
            data=json.dumps({'word': _FAKE_WORD, 'comment': ''}),
        )
        from games.models import AlphabettyOffer
        offer = AlphabettyOffer.objects.get(pk=offer_id)

        _ensure_login_modal_deps()
        anon = Client()
        response = anon.get(f'/alphabetty/{offer.share_hash}/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'Алфавитка #{offer.share_hash}')
        self.assertContains(response, f'/alphabetty/{offer.share_hash}/guess/')
        # A draft is timed by its share hash, like a published Алфавитка.
        timing_url = f'/alphabetty/{offer.share_hash}/timing/'
        self.assertContains(response, timing_url)
        from uuid import uuid4

        from games.models import DailySolveTiming
        attach_anon_cookie(anon, str(uuid4()))
        start = anon.post(
            timing_url,
            data=json.dumps({
                'action': 'start', 'session_id': str(uuid4()), 'event_id': 'e1', 'seq': 1,
                'first_word': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(start.status_code, 200, start.content)
        self.assertTrue(DailySolveTiming.objects.filter(task_group_id=offer.task_group_id).exists())

    def test_hash_like_dislike_works(self):
        user = User.objects.create_user('ab_like_owner', 'ab_like@example.com', 'x')
        Profile.objects.create(
            user=user,
            first_name='А',
            last_name='Б',
            telegram_handle='ab_like_owner',
            telegram_verified=True,
        )
        self.client.force_login(user)
        offer_id = self.client.post(
            '/create_alphabetty/create/',
            content_type='application/json',
            data='{}',
        ).json()['offer']['id']
        self.client.post(
            f'/create_alphabetty/{offer_id}/',
            content_type='application/json',
            data=json.dumps({'word': _FAKE_WORD, 'comment': ''}),
        )
        from games.models import AlphabettyOffer
        offer = AlphabettyOffer.objects.get(pk=offer_id)
        task = Task.objects.get(task_group_id=offer.task_group_id, number='1')

        _ensure_login_modal_deps()
        page = self.client.get(f'/alphabetty/{offer.share_hash}/')
        self.assertEqual(page.status_code, 200)

        response = self.client.post(
            f'/like-dislike/{task.id}/',
            data={'likes': '1', 'dislikes': '0', 'game_id': ALPHABETTY_GAME_ID},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['likes'], 1)
        self.assertEqual(data['dislikes'], 0)
        self.assertTrue(data['liked'])
        self.assertFalse(data['disliked'])

        # Repeated submissions stay idempotent instead of creating duplicates.
        response = self.client.post(
            f'/like-dislike/{task.id}/',
            data={'likes': '1', 'dislikes': '0', 'game_id': ALPHABETTY_GAME_ID},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Like.manager.filter(task=task, user=user).count(), 1)

        # Switching replaces the old reaction; both states cannot remain active.
        response = self.client.post(
            f'/like-dislike/{task.id}/',
            data={'likes': '0', 'dislikes': '1', 'game_id': ALPHABETTY_GAME_ID},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        data = response.json()
        self.assertEqual(data['likes'], 0)
        self.assertEqual(data['dislikes'], 1)
        self.assertFalse(data['liked'])
        self.assertTrue(data['disliked'])
        self.assertEqual(Like.manager.get(task=task, user=user).value, -1)

        # Removing the dislike clears both the DB row and the active UI flag.
        response = self.client.post(
            f'/like-dislike/{task.id}/',
            data={'likes': '0', 'dislikes': '-1', 'game_id': ALPHABETTY_GAME_ID},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        data = response.json()
        self.assertEqual(data['likes'], 0)
        self.assertEqual(data['dislikes'], 0)
        self.assertFalse(data['liked'])
        self.assertFalse(data['disliked'])
        self.assertFalse(Like.manager.filter(task=task, user=user).exists())

    def test_hash_embargo_after_accept_unpublished(self):
        tags = dict(self.game.tags or {})
        tags[ALPHABETTY_PUBLISH_START_TAG] = '2099-01-01T00:00:00+03:00'
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        user = User.objects.create_user('ab_embargo', 'embargo@example.com', 'x')
        Profile.objects.create(
            user=user,
            first_name='А',
            last_name='Б',
            telegram_handle='ab_embargo',
            telegram_verified=True,
        )
        self.client.force_login(user)
        offer_id = self.client.post(
            '/create_alphabetty/create/',
            content_type='application/json',
            data='{}',
        ).json()['offer']['id']
        self.client.post(
            f'/create_alphabetty/{offer_id}/',
            content_type='application/json',
            data=json.dumps({'word': _FAKE_WORD, 'comment': ''}),
        )
        self.client.post(
            f'/create_alphabetty/{offer_id}/send/',
            content_type='application/json',
            data='{}',
        )
        from games.models import AlphabettyOffer
        offer = AlphabettyOffer.objects.get(pk=offer_id)
        accept_alphabetty_offer(offer)
        offer.refresh_from_db()
        self.assertEqual(
            list(offer.task_group.authors.values_list('user_id', flat=True)),
            [user.pk],
        )
        from games.console.games.alphabetty import get_alphabetty_detail, list_alphabetty_rows
        from games.ops.telegram.links import task_play_url
        row = next(item for item in list_alphabetty_rows() if item.link_id == offer.accepted_link_id)
        self.assertEqual(row.site_url, offer.play_url())
        self.assertEqual(get_alphabetty_detail(offer.accepted_link_id)['site_url'], offer.play_url())
        task = offer.task_group.tasks.get(number='1')
        self.assertIn(offer.share_hash, task_play_url(self.game, task))

        _ensure_login_modal_deps()
        anon = Client()
        public = anon.get(f'/alphabetty/{offer.share_hash}/')
        self.assertEqual(public.status_code, 200)

        owner = Client()
        owner.force_login(user)
        allowed = owner.get(f'/alphabetty/{offer.share_hash}/')
        self.assertEqual(allowed.status_code, 200)

    def test_revision_removes_future_slot_but_keeps_offer_task(self):
        from games.club.offers.alphabetty import request_revision
        from games.models import AlphabettyOffer

        tags = dict(self.game.tags or {})
        tags[ALPHABETTY_PUBLISH_START_TAG] = '2099-01-01T00:00:00+03:00'
        self.game.tags = tags
        self.game.save(update_fields=['tags'])
        user = User.objects.create_user('ab_revision', 'revision@example.com', 'x')
        Profile.objects.create(
            user=user, first_name='А', last_name='Б',
            telegram_handle='ab_revision', telegram_verified=True,
        )
        self.client.force_login(user)
        offer_id = self.client.post(
            '/create_alphabetty/create/', content_type='application/json', data='{}',
        ).json()['offer']['id']
        self.client.post(
            f'/create_alphabetty/{offer_id}/',
            content_type='application/json',
            data=json.dumps({'word': _FAKE_WORD, 'comment': ''}),
        )
        self.client.post(
            f'/create_alphabetty/{offer_id}/send/', content_type='application/json', data='{}',
        )
        offer = accept_alphabetty_offer(AlphabettyOffer.objects.get(pk=offer_id))
        link_id = offer.accepted_link_id
        request_revision(offer, admin_note='другое слово')
        offer.refresh_from_db()
        self.assertEqual(offer.status, AlphabettyOffer.STATUS_DRAFT)
        self.assertIsNone(offer.accepted_link_id)
        self.assertFalse(GameTaskGroup.objects.filter(pk=link_id).exists())
        self.assertTrue(Task.objects.filter(task_group_id=offer.task_group_id).exists())
        self.assertNotIn(link_id, [row.link_id for row in list_alphabetty_rows()])

    def test_play_page_pager_neighbors(self):
        _ensure_login_modal_deps()
        checker = CheckerType.objects.get(id='alphabetty')
        tg2 = TaskGroup.objects.create(label='alphabetty:2', checker=checker, points=1)
        Task.objects.create(
            task_group=tg2,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='ГОД',
            answer='ГОД',
            points=1,
        )
        GameTaskGroup.objects.create(
            game=self.game, task_group=tg2, number='2', name='Алфавитка #2',
        )
        # Будущий слот не должен попадать в «Дальше».
        tg_future = TaskGroup.objects.create(label='alphabetty:50000', checker=checker, points=1)
        Task.objects.create(
            task_group=tg_future,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='КОТ',
            answer='КОТ',
            points=1,
        )
        GameTaskGroup.objects.create(
            game=self.game, task_group=tg_future, number='50000', name='Алфавитка #50000',
        )

        r1 = self.client.get('/alphabetty/1/')
        self.assertEqual(r1.status_code, 200)
        self.assertContains(r1, 'href="/alphabetty/2/"')
        self.assertNotContains(r1, 'href="/alphabetty/50000/"')
        self.assertContains(r1, 'Дальше')
        self.assertNotContains(r1, 'new-tg-pager__link--prev')

        r2 = self.client.get('/alphabetty/2/')
        self.assertEqual(r2.status_code, 200)
        self.assertContains(r2, 'href="/alphabetty/1/"')
        self.assertContains(r2, 'Назад')
        self.assertNotContains(r2, 'href="/alphabetty/50000/"')
        self.assertNotContains(r2, 'new-tg-pager__link--next')

    def test_last_redirects_to_latest_published(self):
        checker = CheckerType.objects.get(id='alphabetty')
        tg2 = TaskGroup.objects.create(label='alphabetty:2', checker=checker, points=1)
        Task.objects.create(
            task_group=tg2,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data='ГОД',
            answer='ГОД',
            points=1,
        )
        GameTaskGroup.objects.create(
            game=self.game, task_group=tg2, number='2', name='Алфавитка #2',
        )
        r = self.client.get('/alphabetty/last/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/alphabetty/2/')
        # Ad landings keep their utm/yclid through the hop.
        r = self.client.get('/alphabetty/last/?utm_source=yandex&yclid=42')
        self.assertEqual(r['Location'], '/alphabetty/2/?utm_source=yandex&yclid=42')

    def test_last_without_published_goes_to_hub(self):
        GameTaskGroup.objects.filter(game=self.game).delete()
        r = self.client.get('/alphabetty/last/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/alphabetty/')

    def test_play_page_keeps_hint_label_in_context(self):
        _ensure_login_modal_deps()
        self._anon('hintlabel')
        taken = self.client.post(
            '/alphabetty/1/hint/',
            data=json.dumps({'anon_key': 'hintlabel'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='hintlabel',
        )
        self.assertEqual(taken.json()['hints'], 1)
        page = self.client.get('/alphabetty/1/', HTTP_X_INTEROVES_ANON='hintlabel')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['task_ui']['hints_label'], '1 подсказка')
        self.assertNotIn('alphabetty_hints_label', page.context['task_ui'])
        self.assertEqual(page.context['hints_taken'], 1)
        self.assertNotContains(page, '1 подсказка')

    def test_today_uses_latest_published_when_todays_slot_is_missing(self):
        from datetime import timedelta

        from django.utils import timezone

        from games.daily.page.section import MOSCOW

        today = timezone.now().astimezone(MOSCOW).date()
        start = today - timedelta(days=1)
        self.game.tags = {
            ALPHABETTY_PUBLISH_START_TAG: f'{start.isoformat()}T00:00:00+03:00',
        }
        self.game.save(update_fields=['tags'])

        r = self.client.get('/alphabetty/today/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/alphabetty/1/')

    def test_today_without_published_goes_to_hub(self):
        GameTaskGroup.objects.filter(game=self.game).delete()
        r = self.client.get('/alphabetty/today/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/alphabetty/')

    def test_prefix_endpoint(self):
        r = self.client.get(
            '/alphabetty/1/prefix/',
            {'lo': 'римлянин', 'hi': 'рисунок'},
        )
        self.assertEqual(r.status_code, 200)
        rows = r.json()['rows']
        self.assertEqual(rows[0]['display'], 'РИМ+')

    def test_state_endpoint_uses_anon_header(self):
        self._anon('stateanon')
        self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'год', 'anon_key': 'stateanon'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='stateanon',
        )
        r = self.client.get(
            '/alphabetty/1/state/',
            HTTP_X_INTEROVES_ANON='stateanon',
        )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['status'], 'ok')
        self.assertIn('ГОД', data['earlier'])

    def test_unguessable_secret_allowed_in_support(self):
        from games.console.games.alphabetty import _create_slot
        from games.models import Task
        link = _create_slot(number=99, word='QQNOTAWORD')
        self.assertEqual(link.number, '99')
        self.assertEqual(
            Task.objects.get(task_group=link.task_group, number='1').answer,
            'QQNOTAWORD',
        )

    def test_get_play_state_does_not_create_empty_cts(self):
        from django.contrib.auth.models import User
        user = User.objects.create_user('ab_viewer', 'ab@example.com', 'x')
        before = ChainTaskState.objects.filter(user=user, task=self.task).count()
        payload = get_play_state(game=self.game, task=self.task, user=user)
        self.assertEqual(payload['attempts'], 0)
        self.assertEqual(
            ChainTaskState.objects.filter(user=user, task=self.task).count(),
            before,
        )
        apply_guess(game=self.game, task=self.task, word='год', user=user)
        self.assertEqual(ChainTaskState.objects.filter(user=user, task=self.task).count(), 1)

    def test_invalid_guess_does_not_create_chain_task_state(self):
        before = ChainTaskState.objects.filter(anon_key='inv1', task=self.task).count()
        self._anon('inv1')
        r = self.client.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': 'QQNOTAWORD', 'anon_key': 'inv1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='inv1',
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['status'], 'invalid')
        self.assertEqual(
            ChainTaskState.objects.filter(anon_key='inv1', task=self.task).count(),
            before,
        )

    def test_suggest_and_approve_makes_word_valid(self):
        self.assertFalse(is_valid_guess(_FAKE_WORD))
        self._anon('sug1')
        r = self.client.post(
            '/alphabetty/1/suggest/',
            data=json.dumps({'word': _FAKE_WORD, 'anon_key': 'sug1'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='sug1',
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['status'], 'ok')
        obj = AlphabettyDictSuggestion.objects.get(word=_FAKE_WORD)
        self.assertEqual(obj.status, AlphabettyDictSuggestion.STATUS_PENDING)

        # Автору слово сразу валидно в личном словаре, но не глобально.
        self.assertTrue(is_valid_guess(_FAKE_WORD, anon_key='sug1'))
        self.assertFalse(is_valid_guess(_FAKE_WORD, anon_key='other'))
        self.assertFalse(is_valid_guess(_FAKE_WORD))

        # Отдельный Client: иначе cookie анонимной личности от sug1 перебьёт header.
        c2 = Client()
        self._anon('sug2', c2)
        r2 = c2.post(
            '/alphabetty/1/suggest/',
            data=json.dumps({'word': _FAKE_WORD, 'anon_key': 'sug2'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='sug2',
        )
        self.assertEqual(r2.json()['status'], 'already_pending')
        self.assertEqual(
            r2.json()['message'],
            f'Слова {_FAKE_WORD} нет в словаре, но мы добавили его для вас',
        )
        obj.refresh_from_db()
        self.assertEqual(obj.suggest_count, 2)
        self.assertTrue(is_valid_guess(_FAKE_WORD, anon_key='sug2'))

        approve_suggestions(AlphabettyDictSuggestion.objects.filter(pk=obj.pk))
        invalidate_approved_extras()
        self.assertTrue(is_valid_guess(_FAKE_WORD))

        # После approve guess принимает слово
        c3 = Client()
        self._anon('sug3', c3)
        r3 = c3.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': _FAKE_WORD, 'anon_key': 'sug3'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='sug3',
        )
        self.assertEqual(r3.json()['status'], 'earlier')  # Б… < СЛОВО

    def test_suggest_makes_guess_valid_for_proposer(self):
        suggest_word(_FAKE_WORD, anon_key='me-only')
        c_me = Client()
        self._anon('me-only', c_me)
        r = c_me.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': _FAKE_WORD, 'anon_key': 'me-only'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='me-only',
        )
        self.assertEqual(r.json()['status'], 'earlier')
        c_other = Client()
        self._anon('stranger', c_other)
        r_other = c_other.post(
            '/alphabetty/1/guess/',
            data=json.dumps({'word': _FAKE_WORD, 'anon_key': 'stranger'}),
            content_type='application/json',
            HTTP_X_INTEROVES_ANON='stranger',
        )
        self.assertEqual(r_other.json()['status'], 'invalid')

    def test_approve_for_answer_adds_to_answer_pool(self):
        suggest_word('ЮЮЮЮЮЮЮЮЮЮ', anon_key='ans1')
        qs = AlphabettyDictSuggestion.objects.filter(word='ЮЮЮЮЮЮЮЮЮЮ')
        self.assertNotIn('ЮЮЮЮЮЮЮЮЮЮ', get_answer_pool())
        approve_suggestions_for_answer(qs)
        invalidate_approved_extras()
        self.assertTrue(is_valid_guess('ЮЮЮЮЮЮЮЮЮЮ'))
        self.assertIn('ЮЮЮЮЮЮЮЮЮЮ', get_answer_pool())
        self.assertEqual(
            AlphabettyDictSuggestion.objects.get(word='ЮЮЮЮЮЮЮЮЮЮ').status,
            AlphabettyDictSuggestion.STATUS_APPROVED_ANSWER,
        )
        # Обычный approve не даунгрейдит ApprovedAnswer
        approve_suggestions(qs)
        self.assertEqual(
            AlphabettyDictSuggestion.objects.get(word='ЮЮЮЮЮЮЮЮЮЮ').status,
            AlphabettyDictSuggestion.STATUS_APPROVED_ANSWER,
        )

    def test_reject_keeps_word_invalid_globally(self):
        suggest_word('ЗЗЗЗЗЗЗЗЗЗЗЗЗ', anon_key='rej1')
        qs = AlphabettyDictSuggestion.objects.filter(word='ЗЗЗЗЗЗЗЗЗЗЗЗЗ')
        reject_suggestions(qs)
        invalidate_approved_extras()
        self.assertFalse(is_valid_guess('ЗЗЗЗЗЗЗЗЗЗЗЗЗ'))
        # У автора остаётся в личном словаре
        self.assertTrue(is_valid_guess('ЗЗЗЗЗЗЗЗЗЗЗЗЗ', anon_key='rej1'))
        self.assertEqual(
            AlphabettyDictSuggestion.objects.get(word='ЗЗЗЗЗЗЗЗЗЗЗЗЗ').status,
            AlphabettyDictSuggestion.STATUS_REJECTED,
        )

    def test_rare_task_answer_is_accepted_without_wide_dictionary(self):
        checker = CheckerType.objects.get(id='alphabetty')
        tg = TaskGroup.objects.create(label='ab-round-test', checker=checker, points=10)
        task = Task.objects.create(
            task_group=tg,
            number='1',
            task_type='alphabetty',
            checker=checker,
            checker_data=_FAKE_WORD,
            answer=_FAKE_WORD,
            points=10,
        )
        GameTaskGroup.objects.create(
            game=self.game,
            task_group=tg,
            number='77',
            name='Алфавитка #77',
        )
        self.assertFalse(is_valid_guess(_FAKE_WORD))
        self.assertTrue(is_valid_guess(_FAKE_WORD, task=task))
        result = apply_guess(
            game=self.game,
            task=task,
            word=_FAKE_WORD,
            anon_key='create1',
        )
        self.assertEqual(result['status'], 'correct')
        self.assertTrue(result['won'])
