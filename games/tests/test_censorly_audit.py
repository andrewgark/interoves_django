"""Pre-publication matching audit: queueing, the worker run and the admin report."""
from datetime import datetime, timezone as dt_timezone
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from games.console.http.constants import SUPPORT_CONSOLE_GROUP
from games.models import CensorlyAuditGroup, CensorlyJudgeVerdict, GameTaskGroup
from games.puzzles.censorly.article import audit as job
from games.puzzles.censorly.offline.tools.review.article_audit import Audit
from games.tests.test_censorly import _make_puzzle_task


def _root_row(guess, surface, target, cause, p_close=0.8, risk=1.0, verdict='shifted', via=''):
    return {
        'guess': guess, 'surfaces': surface, 'target': target, 'reading': target, 'via': via or target,
        'cause': cause,
        'shared': 'fam:x+' + cause, 'title': 0, 'verdict': verdict, 'p_close': p_close, 'risk': risk,
    }


def _audit(**extra):
    base = Audit(title='Русалка', tokens=100, guesses=2000)
    base.root = [
        _root_row('часто', 'чащу', 'чаща', 'sense:frequency', 0.72),
        _root_row('частый', 'чащу', 'чаща', 'sense:frequency', 0.66, via='частить'),
        _root_row('полагать', 'сложился', 'сложиться', 'sense:review_laying', 0.78),
        _root_row('русалочий', 'русалки', 'русалка', 'sense:mermaid', 0.05, 0, 'derived'),
    ]
    base.reading = [{'surface': 'берегу', 'lemma': 'берег', 'guesses': 'оберег беречь', 'lemma_count': 4}]
    base.rootless = [{
        'lemma': 'курский', 'surfaces': 'курской', 'candidates': [
            {'word': 'курск', 'sources': 'wiktionary', 'verdict': 'open', 'confidence': 0.74},
            {'word': 'курс', 'sources': 'ending', 'verdict': 'open', 'confidence': 0.2},
        ],
    }]
    base.lemma = [
        # мель and мелить are different dictionary meanings: a wrong lemma matters.
        {'surface': 'мели', 'lemma': 'мелить', 'readings': 'мелить мель мести', 'choice': 'мель',
         'confidence': 1.0},
        # умерший and умереть match the same way: not reported.
        {'surface': 'умершей', 'lemma': 'умерший', 'readings': 'умереть умерший', 'choice': 'умереть',
         'confidence': 0.9},
    ]
    for key, value in extra.items():
        setattr(base, key, value)
    return base


def _report(audit, **kwargs):
    groups, decided = job.open_groups(audit)
    options = dict(number='70', reason='scheduled', judged=True, seconds=95, groups=groups, decided=decided)
    options.update(kwargs)
    return job.report_text(audit, **options)


class ReportTextTests(TestCase):
    def test_lists_groups_lemmas_leaks_and_missed_openings(self):
        text = _report(_audit())
        self.assertIn('Цензурка №70 «Русалка»', text)
        self.assertIn('Завтрашняя статья', text)
        # One line per dictionary entry, numbered like its buttons.
        self.assertIn('3 пар в 2 группах', text)
        # Two pairs outweigh one: the frequency group comes first.
        self.assertIn('1. <code>sense:frequency</code>: часто → чащу, частый → чащу (как «частить»)', text)
        self.assertIn('2. <code>sense:review_laying</code>: полагать → сложился', text)
        # Jev keeps русалочий → русалки open: not listed.
        self.assertNotIn('русалочий', text)
        self.assertIn('мели: в статье «мелить», по смыслу «мель»', text)
        self.assertNotIn('умершей', text)
        self.assertIn('оберег, беречь → берегу', text)
        # Only confident answers count: курс stays out.
        self.assertIn('курской ← курск', text)
        self.assertNotIn('курс,', text)

    def test_what_opens_the_title_comes_first(self):
        reading = [{'surface': 'души', 'lemma': 'душа', 'guesses': 'душить удушье', 'lemma_count': 23, 'title': 1}]
        text = _report(_audit(reading=reading))
        self.assertIn('⚠️ <b>Открывают заголовок</b> (1):\nдушить, удушье → души (вся лемма «душа»)', text)
        self.assertLess(text.index('Открывают заголовок'), text.index('Открывается через корень'))
        self.assertNotIn('Открывают заголовок', _report(_audit()))

    def test_long_lists_are_cut_to_the_telegram_limit(self):
        root = [
            _root_row('слово{}'.format(i) * 3, 'цель{}'.format(i) * 3, 'цель{}'.format(i), 'sense:s{}'.format(i))
            for i in range(400)
        ]
        reading = [
            {'surface': 'форма{}'.format(i) * 4, 'lemma': 'лемма{}'.format(i) * 4, 'guesses': 'а б в', 'lemma_count': 2}
            for i in range(300)
        ]
        text = _report(_audit(root=root, reading=reading), reason='console')
        self.assertLessEqual(len(text), job.TELEGRAM_LIMIT)
        self.assertIn('… и ещё 390 групп', text)
        self.assertIn('10. <code>', text)

    def test_without_a_jev_key_only_the_exact_list_is_sent(self):
        text = job.report_text(_audit(), number='70', reason='console', judged=False, seconds=1)
        self.assertIn('Ключ Jev не настроен', text)
        self.assertNotIn('часто', text)
        self.assertNotIn('мели', text)
        self.assertIn('берегу', text)


class VerdictCacheTests(TestCase):
    def test_round_trip_and_repeated_keys_are_ignored(self):
        store = job.DbVerdictCache()
        row = {'key': 'k1', 'model': 'jev', 'prompt': 'C2bx', 'guess': 'часто', 'target': 'чаща',
               'verdict': 'shifted', 'confidence': 0.72, 'input_tokens': 680}
        store.add([row])
        store.add([dict(row, verdict='same')])
        self.assertEqual(
            store.lookup(['k1', 'k2']),
            {'k1': {'verdict': 'shifted', 'confidence': 0.72, 'guess': 'часто'}},
        )
        self.assertEqual(CensorlyJudgeVerdict.objects.count(), 1)


class QueueTests(TestCase):
    def setUp(self):
        cache.clear()
        self.game, self.task, self.share_hash, _ = _make_puzzle_task(title='Казань', body='Казань — город.')
        GameTaskGroup.objects.filter(task_group=self.task.task_group).update(number='5')
        self.game.tags = {'censorly_publish_start': '2026-12-08'}
        self.game.save(update_fields=['tags'])

    def _at(self, hour, minute):
        # Moscow is UTC+3.
        return datetime(2026, 12, 11, hour - 3, minute, tzinfo=dt_timezone.utc)

    @patch('games.ops.telegram.bot.alerts.publish_admin_alert', return_value=True)
    def test_tomorrows_article_is_queued_once_at_2130_moscow(self, publish):
        from games.ops.reports.evening import mark_done

        self.assertFalse(job.queue_tomorrow_audit(self._at(21, 29)))
        # 22:30 Yerevan is 21:30 Moscow. Matching waits until the 22:15 homonym report has run.
        mark_done('censorly_homonyms', self.task.pk)
        # 12 December is number 5 when number 1 opened on 8 December.
        self.assertTrue(job.queue_tomorrow_audit(self._at(21, 30)))
        self.assertFalse(job.queue_tomorrow_audit(self._at(21, 31)))
        publish.assert_called_once()
        payload = publish.call_args.kwargs['payload']
        self.assertEqual(payload, {
            'task_id': self.task.pk, 'number': '5', 'reason': 'scheduled',
            'report': 'censorly_match', 'long': True,
        })
        self.assertEqual(publish.call_args.kwargs['alert'], 'evening_report')

    @patch('games.ops.telegram.bot.alerts.publish_admin_alert', return_value=True)
    def test_console_button_queues_and_a_second_press_waits(self, publish):
        staff = User.objects.create_user('audit_staff', 'a@example.com', 'x')
        group, _ = Group.objects.get_or_create(name=SUPPORT_CONSOLE_GROUP)
        group.user_set.add(staff)
        client = Client()
        client.force_login(staff)
        url = reverse('support:censorly_audit')
        first = client.post(url, {'number': '5'}, content_type='application/json')
        second = client.post(url, {'number': '5'}, content_type='application/json')
        self.assertEqual(first.json(), {'ok': True, 'queued': True})
        self.assertEqual(second.json(), {'ok': True, 'queued': False})
        self.assertEqual(publish.call_args.kwargs['payload']['reason'], 'console')
        self.assertEqual(client.post(url, {'number': '99'}, content_type='application/json').status_code, 400)


class RunTests(TestCase):
    def setUp(self):
        cache.clear()
        _game, self.task, _hash, _ = _make_puzzle_task(title='Казань', body='Казань — город на Волге.')

    def _run(self, send):
        with patch(
            'games.puzzles.censorly.offline.tools.review.article_audit.audit_article', return_value=_audit(),
        ) as audit_article, patch('games.puzzles.censorly.article.audit.typed_guesses', return_value={'город': 9}):
            self.assertTrue(job.run_audit({'task_id': self.task.pk, 'number': '5', 'reason': 'console'}))
        return audit_article, send.call_args

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_worker_runs_the_audit_and_sends_the_report_with_buttons(self, send):
        audit_article, sent = self._run(send)
        kwargs = audit_article.call_args.kwargs
        self.assertTrue(kwargs['jev_root'] and kwargs['jev_rootless'])
        self.assertFalse(kwargs['jev_lemma'])
        self.assertIsInstance(kwargs['root_cache'], job.DbVerdictCache)
        self.assertIn('часто → чащу', sent.args[0])
        groups = list(CensorlyAuditGroup.objects.order_by('pk'))
        self.assertEqual(
            [group.cause for group in groups],
            ['sense:frequency', 'sense:review_laying', 'rootless', 'reading:берег'],
        )
        self.assertEqual(groups[0].pairs, [['часто', 'чаща', 'чаща', 'чащу'], ['частый', 'чаща', 'чаща', 'чащу']])
        # The sections without buttons are stored too: only Jev's «should open» candidates.
        self.assertEqual(groups[2].pairs, [['курск', 'курский', '', 'курской']])
        self.assertEqual(groups[3].pairs, [['оберег', 'берег', 'берег', 'берегу'], ['беречь', 'берег', 'берег', 'берегу']])
        keyboard = sent.kwargs['reply_markup']['inline_keyboard']
        self.assertEqual(len(keyboard), 2)
        self.assertEqual(keyboard[1][0], {'text': '2 ✅ норм', 'callback_data': 'czaudit:keep:{}'.format(groups[1].pk)})
        self.assertEqual(keyboard[0][1], {'text': '1 🔧 чинить', 'callback_data': 'czaudit:fix:{}'.format(groups[0].pk)})

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_a_decided_group_is_not_reported_again(self, send):
        from games.ops.telegram.bot.callbacks import handle_callback_query

        _audit_article, sent = self._run(send)
        group = CensorlyAuditGroup.objects.get(cause='sense:frequency')
        markup = sent.kwargs['reply_markup']
        with patch('games.ops.telegram.transport.api.answer_callback_query') as answer, \
                patch('games.ops.telegram.transport.api.edit_message_reply_markup') as edit:
            handle_callback_query({
                'id': 'cb1', 'data': 'czaudit:keep:{}'.format(group.pk),
                'message': {'chat': {'id': 1}, 'message_id': 7, 'reply_markup': markup},
            })
        group.refresh_from_db()
        self.assertEqual(group.decision, 'keep')
        self.assertIn('норм', answer.call_args.args[1])
        rows = edit.call_args.kwargs['reply_markup']['inline_keyboard']
        self.assertEqual(rows[0], [{'text': '1 ✅ норм', 'callback_data': 'czaudit:done:{}'.format(group.pk)}])
        self.assertEqual(len(rows[1]), 2)
        # The next run: часто/частый → чаща are settled.
        _audit_article, sent = self._run(send)
        self.assertNotIn('часто', sent.args[0])
        self.assertIn('ещё 2 решено раньше', sent.args[0])

    @patch('games.ops.telegram.bot.notify.send_admin_message', return_value=True)
    def test_shadow_dispatches_the_alert(self, send):
        from games.ops.telegram.bot.shadow import run_admin_alert_live

        with patch('games.puzzles.censorly.article.audit.run_audit', return_value=True) as run:
            run_admin_alert_live(alert='censorly_article_audit', payload={'task_id': 1})
        run.assert_called_once()
