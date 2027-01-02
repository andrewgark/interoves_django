"""«Предложить как находку»: голоса игроков, решения админа и автора, Telegram."""

import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import OperationalError
from django.test import TestCase
from django.urls import reverse

from games.club.offers.salad import create_offer, update_offer_content
from games.console.games.salad import create_word_salad
from games.models import (
    ChainTaskState,
    CheckerType,
    Game,
    HTMLPage,
    Profile,
    Project,
    SaladDictWord,
    SaladFindSuggestion,
    SaladFindVote,
    Task,
    WordSaladOffer,
    WordSaladRecheckJob,
)
from games.notifications.models import Notification
from games.puzzles.salad.find_suggestions import (
    FindSuggestionError,
    answer_removal_error,
    category_of,
    decide,
    decision_options,
    needs_confirmation,
    propose,
    resolve_target,
    salad_title,
)
from games.puzzles.salad.rules import extra_found_word, parse_task_puzzle
from games.site.session.gameplay_context import issue_gameplay_context

S = SaladFindSuggestion
# A snake through the grid: BCDE / FGHI (reversed row) / JKLM / NOPQ.
GRID = ['B', 'C', 'D', 'E', 'I', 'H', 'G', 'F', 'J', 'K', 'L', 'M', 'Q', 'P', 'O', 'N']
GRID_TEXT = 'B C D E\nI H G F\nJ K L M\nQ P O N'
WORDS = ['BCDEFGHIJKLMNOPQ']
# E(3) → F(7) → G(6): a path of neighbours.
EFG_PATH = [3, 7, 6]


def _reference_rows():
    Project.objects.get_or_create(pk='main', defaults={})
    Project.objects.get_or_create(pk='sections', defaults={})
    CheckerType.objects.get_or_create(pk='word_salad')
    for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})


def _user(username, *, telegram_user_id=None):
    user = User.objects.create_user(username, password='x')
    Profile.objects.create(
        user=user, first_name='Анна', last_name='Автор',
        telegram_handle=username.replace('-', '_')[:32],
        telegram_verified=telegram_user_id is not None,
        telegram_user_id=telegram_user_id,
    )
    return user


def _set_lists(task, words=WORDS, rare=(), near=()):
    data = {'grid': GRID, 'words': list(words)}
    if rare:
        data['rare_words'] = list(rare)
    if near:
        data['near_words'] = list(near)
    Task.objects.filter(pk=task.pk).update(checker_data=json.dumps(data), answer='')
    task.refresh_from_db()
    return task


class DailySaladSuggestionTests(TestCase):
    def setUp(self):
        _reference_rows()
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        self.task = _set_lists(Task.objects.get(pk=detail['task_id']), rare=['FGH'])
        self.game = Game.objects.get(pk='salad')
        self.player = _user('find-player')
        self.other = _user('find-other')
        self.admin = User.objects.create_user('find-admin', is_staff=True)

    def _propose(self, **kwargs):
        kwargs.setdefault('user', self.player)
        with patch('games.ops.telegram.bot.salad_finds.send_admin_suggestion') as send:
            with self.captureOnCommitCallbacks(execute=True):
                result = propose(self.task, **kwargs)
        return result, send

    def test_daily_salad_goes_to_the_admin(self):
        self.assertEqual(resolve_target(self.task).recipient, S.RECIPIENT_ADMIN)
        result, send = self._propose(category=S.CATEGORY_RARE, path=EFG_PATH)
        self.assertEqual(result['word'], 'EFG')
        self.assertEqual(result['recipient'], S.RECIPIENT_ADMIN)
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(suggestion.current_category, S.CATEGORY_WRONG)
        send.assert_called_once_with(suggestion.pk)

    def test_votes_fold_into_one_suggestion_and_message(self):
        self._propose(category=S.CATEGORY_RARE, path=EFG_PATH)
        _result, send = self._propose(category=S.CATEGORY_NEAR, word='efg', user=self.other)
        send.assert_not_called()
        # The same player changing their mind keeps one vote.
        self._propose(category=S.CATEGORY_ANSWER, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(
            sorted(SaladFindVote.objects.filter(suggestion=suggestion).values_list('category', flat=True)),
            [S.CATEGORY_ANSWER, S.CATEGORY_NEAR],
        )

    def test_same_category_and_broken_paths_are_refused(self):
        with self.assertRaisesMessage(FindSuggestionError, 'уже ответ'):
            propose(self.task, category=S.CATEGORY_ANSWER, word=WORDS[0], user=self.player)
        with self.assertRaisesMessage(FindSuggestionError, 'уже находка вне зачёта'):
            propose(self.task, category=S.CATEGORY_RARE, word='FGH', user=self.player)
        with self.assertRaisesMessage(FindSuggestionError, 'Некорректная дорожка'):
            propose(self.task, category=S.CATEGORY_RARE, path=[0, 2, 3], user=self.player)
        with self.assertRaisesMessage(FindSuggestionError, 'нет на сетке'):
            propose(self.task, category=S.CATEGORY_RARE, word='BQ', user=self.player)
        with self.assertRaisesMessage(FindSuggestionError, 'Выделите слово'):
            propose(self.task, category=S.CATEGORY_RARE, path=[], user=self.player)

    def test_one_and_two_letter_words_can_be_proposed(self):
        self._propose(category=S.CATEGORY_RARE, path=[0, 1])
        self._propose(category=S.CATEGORY_RARE, path=[2])
        self.assertEqual(
            sorted(SaladFindSuggestion.objects.values_list('word', flat=True)), ['BC', 'D'],
        )

    def test_admin_decision_edits_the_salad_rechecks_and_tells_the_voter(self):
        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            decide(suggestion.pk, S.CATEGORY_NEAR, by_user=self.admin, admin=True)
        self.task.refresh_from_db()
        _grid, words, rare, near = parse_task_puzzle(self.task.checker_data, self.task.answer)
        self.assertEqual((words, rare, near), (WORDS, ['FGH'], ['EFG']))
        self.assertTrue(WordSaladRecheckJob.objects.filter(task=self.task, game=self.game).exists())
        suggestion.refresh_from_db()
        self.assertEqual((suggestion.status, suggestion.decided_category), (S.STATUS_APPLIED, S.CATEGORY_NEAR))
        notice = Notification.objects.get(user=self.player, kind='salad.find_decided')
        self.assertEqual(notice.payload['suggestion_id'], suggestion.pk)
        with self.assertRaisesMessage(FindSuggestionError, 'Уже решено'):
            decide(suggestion.pk, S.CATEGORY_RARE, admin=True)

    def test_decision_survives_a_deadlock(self):
        from games.ops.workers.jobs import salad as jobs

        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()
        enqueue = jobs.enqueue_word_salad_recheck
        calls = []

        def deadlock_once(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise OperationalError(1213, 'Deadlock found when trying to get lock')
            return enqueue(**kwargs)

        with patch.object(jobs, 'enqueue_word_salad_recheck', side_effect=deadlock_once):
            with self.captureOnCommitCallbacks(execute=True):
                decide(suggestion.pk, S.CATEGORY_NEAR, by_user=self.admin, admin=True)
        self.assertEqual(len(calls), 2)
        self.task.refresh_from_db()
        self.assertEqual(parse_task_puzzle(self.task.checker_data, self.task.answer)[3], ['EFG'])
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, S.STATUS_APPLIED)
        self.assertEqual(Notification.objects.filter(user=self.player, kind='salad.find_decided').count(), 1)

    def test_moving_a_rare_word_off_theme_adds_it_to_the_dictionary(self):
        self._propose(category=S.CATEGORY_EXTRA, word='FGH')
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(suggestion.current_category, S.CATEGORY_RARE)
        decide(suggestion.pk, S.CATEGORY_EXTRA, by_user=self.admin, admin=True)
        self.task.refresh_from_db()
        _grid, _words, rare, _near = parse_task_puzzle(self.task.checker_data, self.task.answer)
        self.assertEqual(rare, [])
        added = SaladDictWord.objects.get(word='FGH')
        self.assertEqual(added.source, SaladDictWord.SOURCE_ADMIN)
        self.assertEqual(extra_found_word('fgh', WORDS), 'FGH')
        self.assertEqual(category_of('FGH', WORDS, [], []), S.CATEGORY_EXTRA)

    def test_new_answer_is_appended(self):
        self._propose(category=S.CATEGORY_ANSWER, path=EFG_PATH)
        decide(SaladFindSuggestion.objects.get().pk, S.CATEGORY_ANSWER, by_user=self.admin, admin=True)
        self.task.refresh_from_db()
        self.assertEqual(parse_task_puzzle(self.task.checker_data, '')[1], WORDS + ['EFG'])

    def test_an_answer_the_grid_needs_can_only_be_rejected(self):
        from games.ops.telegram.bot.salad_finds import format_message, keyboard

        self._propose(category=S.CATEGORY_RARE, word=WORDS[0].lower())
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(suggestion.current_category, S.CATEGORY_ANSWER)
        self.assertEqual(decision_options(suggestion), [])
        self.assertIn('единственный ответ', format_message(suggestion, for_admin=True))
        callbacks = [b['callback_data'] for row in keyboard(suggestion)['inline_keyboard'] for b in row]
        self.assertEqual(callbacks, ['saladfind:reject:{}'.format(suggestion.pk)])
        with self.assertRaisesMessage(FindSuggestionError, 'единственный ответ'):
            decide(suggestion.pk, S.CATEGORY_RARE, by_user=self.admin, admin=True)

        # Without JKL the letters J, K, L would be needed by nothing but the long answer: still fine;
        # without the long answer, most letters are spare.
        _set_lists(self.task, words=WORDS + ['JKL'])
        self.assertIn('лишними станут буквы B (клетка 1)', answer_removal_error(self.task, WORDS[0]))
        self.assertEqual(answer_removal_error(self.task, 'JKL'), '')

    def test_admin_moves_an_answer_and_hints_follow_the_answers(self):
        from games.models import Attempt
        from games.ops.telegram.bot.salad_finds import handle_callback_query

        _set_lists(self.task, words=WORDS + ['EFG', 'JKL'], rare=['FGH'])
        hints = {
            index: Attempt.manager.create(
                task=self.task, game=self.game, user=self.player, status='Partial',
                text=json.dumps({'action': 'hint', 'word_index': index, 'hint_number': 1}),
            )
            for index in (0, 1, 2)
        }
        # The player found EFG and took a hint on JKL: their board, by answer numbers.
        board = ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.player, game_mode='general',
            state=json.dumps({'solved_indices': [1], 'hint_counts': {'2': 1}, 'active': list(range(16))}),
        )
        self._propose(category=S.CATEGORY_NEAR, word='EFG')
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(suggestion.current_category, S.CATEGORY_ANSWER)

        callback = {'id': 'cb', 'from': {'id': 1}, 'message': {'message_id': 9, 'chat': {'id': -1}}}
        with patch('games.ops.telegram.transport.api.answer_callback_query'), \
                patch('games.ops.telegram.transport.api.edit_message_reply_markup') as edit:
            handle_callback_query(dict(callback, data='saladfind:near:{}'.format(suggestion.pk)), is_admin=True)
            confirm = edit.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]
            self.assertIn('убрать из ответов', confirm['text'])
            self.assertEqual(confirm['callback_data'], 'saladfind:nearok:{}'.format(suggestion.pk))
            suggestion.refresh_from_db()
            self.assertEqual(suggestion.status, S.STATUS_PENDING)
            handle_callback_query(dict(callback, data=confirm['callback_data']), is_admin=True)

        suggestion.refresh_from_db()
        self.assertEqual((suggestion.status, suggestion.decided_category), (S.STATUS_APPLIED, S.CATEGORY_NEAR))
        self.task.refresh_from_db()
        _grid, words, rare, near = parse_task_puzzle(self.task.checker_data, self.task.answer)
        self.assertEqual((words, rare, near), (WORDS + ['JKL'], ['FGH'], ['EFG']))
        self.assertEqual(
            {index: json.loads(Attempt.manager.get(pk=hint.pk).text)['word_index'] for index, hint in hints.items()},
            {0: 0, 1: -1, 2: 1},
        )
        board.refresh_from_db()
        state = json.loads(board.state)
        self.assertEqual(
            (state['solved_indices'], state['hint_counts'], state['found_rare_words']), ([], {'1': 1}, ['EFG']),
        )
        self.assertTrue(WordSaladRecheckJob.objects.filter(task=self.task, game=self.game).exists())

    def test_decider_sees_the_category_the_word_has_now(self):
        from games.ops.telegram.bot.salad_finds import format_message

        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        # Before anyone decides, EFG becomes an answer by an edit of the lists.
        _set_lists(self.task, words=WORDS + ['EFG'], rare=['FGH'])
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(suggestion.current_category, S.CATEGORY_WRONG)
        self.assertEqual(decision_options(suggestion), [S.CATEGORY_EXTRA, S.CATEGORY_NEAR, S.CATEGORY_RARE])
        self.assertTrue(needs_confirmation(suggestion, S.CATEGORY_NEAR))
        self.assertIn('Предложение убрать ответ', format_message(suggestion, for_admin=True))

    def test_reject_changes_nothing(self):
        self._propose(category=S.CATEGORY_ANSWER, path=EFG_PATH)
        before = self.task.checker_data
        decide(SaladFindSuggestion.objects.get().pk, 'reject', admin=True)
        self.task.refresh_from_db()
        self.assertEqual(self.task.checker_data, before)
        self.assertEqual(SaladFindSuggestion.objects.get().status, S.STATUS_REJECTED)

    def test_a_player_cannot_decide_a_daily_salad(self):
        self._propose(category=S.CATEGORY_RARE, path=EFG_PATH)
        with self.assertRaisesMessage(FindSuggestionError, 'только автор'):
            decide(SaladFindSuggestion.objects.get().pk, S.CATEGORY_RARE, by_user=self.player)

    def test_endpoint_needs_the_page_token(self):
        url = reverse('ui_salad_find_suggest', args=[self.task.pk])
        self.client.force_login(self.player)
        body = {'category': 'rare', 'path': EFG_PATH}
        response = self.client.post(url, json.dumps(body), content_type='application/json')
        self.assertEqual(response.status_code, 409)
        body['gameplay_context'] = issue_gameplay_context(task=self.task, game=self.game, user=self.player)
        with patch('games.ops.telegram.bot.salad_finds.send_admin_suggestion'):
            response = self.client.post(
                url, json.dumps(body), content_type='application/json',
                HTTP_REFERER='http://testserver/salad/7/',
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['word'], 'EFG')
        self.assertEqual(SaladFindSuggestion.objects.get().page_path, '/salad/7/')

    def test_comment_is_kept_and_shown_to_the_admin(self):
        from games.ops.telegram.bot.salad_finds import format_message

        self._propose(category=S.CATEGORY_RARE, path=EFG_PATH, comment='  тоже   по теме,\n просто редкое ')
        suggestion = SaladFindSuggestion.objects.get()
        self.assertEqual(SaladFindVote.objects.get().comment, 'тоже по теме, просто редкое')
        text = format_message(suggestion, for_admin=True)
        self.assertIn('Находка вне зачёта: <i>тоже по теме, просто редкое</i>', text)

    def test_long_comment_is_cut(self):
        self._propose(category=S.CATEGORY_RARE, path=EFG_PATH, comment='я' * 500)
        self.assertEqual(len(SaladFindVote.objects.get().comment), 300)

    def test_a_later_comment_reaches_the_admin_as_a_reply(self):
        self._propose(category=S.CATEGORY_RARE, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()
        SaladFindSuggestion.objects.filter(pk=suggestion.pk).update(admin_message_id=77)
        with patch('games.ops.telegram.bot.notify.send_admin_message_result') as send:
            with self.captureOnCommitCallbacks(execute=True):
                propose(self.task, category=S.CATEGORY_NEAR, word='EFG', user=self.other, comment='другая форма')
            # A repeat of the same comment sends nothing new.
            with self.captureOnCommitCallbacks(execute=True):
                propose(self.task, category=S.CATEGORY_NEAR, word='EFG', user=self.other, comment='другая форма')
        send.assert_called_once()
        self.assertIn('другая форма', send.call_args.args[0])
        self.assertEqual(send.call_args.kwargs['reply_to_message_id'], 77)

    def test_endpoint_passes_the_comment(self):
        url = reverse('ui_salad_find_suggest', args=[self.task.pk])
        self.client.force_login(self.player)
        body = {
            'category': 'rare', 'path': EFG_PATH, 'comment': 'по теме',
            'gameplay_context': issue_gameplay_context(task=self.task, game=self.game, user=self.player),
        }
        with patch('games.ops.telegram.bot.salad_finds.send_admin_suggestion'):
            response = self.client.post(url, json.dumps(body), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(SaladFindVote.objects.get().comment, 'по теме')


class AnswerRenumberingTests(TestCase):
    """Any edit of the answers renumbers boards and hints at once (salad/reindex.py)."""

    def setUp(self):
        _reference_rows()
        with patch('games.realtime.track_compat.track_task_change'):
            detail = create_word_salad()
        self.task = _set_lists(Task.objects.get(pk=detail['task_id']), words=WORDS + ['EFG', 'JKL'])
        self.game = Game.objects.get(pk='salad')
        self.player = _user('renumber-player')

    def _hint(self, index):
        from games.models import Attempt

        return Attempt.manager.create(
            task=self.task, game=self.game, user=self.player, status='Partial',
            text=json.dumps({'action': 'hint', 'word_index': index, 'hint_number': 1}),
        )

    def _save_words(self, words, task=None):
        task = task or Task.objects.get(pk=self.task.pk)
        task.checker_data = json.dumps({'grid': GRID, 'words': words})
        task.answer = ''
        task.save(update_fields=['checker_data', 'answer'], skip_semantics_reconciliation=True)
        return task

    def test_reordered_answers_carry_boards_and_hints(self):
        from games.models import Attempt

        hint = self._hint(2)
        board = ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.player, game_mode='general',
            state=json.dumps({'solved_indices': [0, 2], 'hint_counts': {'1': 1}}),
        )
        self._save_words(['JKL', WORDS[0], 'EFG'])
        state = json.loads(ChainTaskState.objects.get(pk=board.pk).state)
        # LONG 0→1, EFG 1→2, JKL 2→0.
        self.assertEqual((state['solved_indices'], state['hint_counts']), ([0, 1], {'2': 1}))
        self.assertEqual(json.loads(Attempt.manager.get(pk=hint.pk).text)['word_index'], 0)

    def test_same_order_touches_nothing(self):
        board = ChainTaskState.objects.create(
            task=self.task, game=self.game, user=self.player, game_mode='general',
            state=json.dumps({'solved_indices': [2]}),
        )
        before = ChainTaskState.objects.get(pk=board.pk).state
        self._save_words(WORDS + ['EFG', 'JKL', 'FGH'])
        self.assertEqual(ChainTaskState.objects.get(pk=board.pk).state, before)

    def test_a_move_from_before_the_edit_is_judged_by_the_new_lists(self):
        from games.gameplay.attempts import check_attempt
        from games.models import Attempt

        stale = Task.objects.get(pk=self.task.pk)
        self._save_words(WORDS + ['JKL'])
        attempt = Attempt(
            task=stale, game=self.game, user=self.player,
            text=json.dumps({'action': 'solve', 'path': [8, 9, 10]}),
        )
        with patch('games.realtime.track_compat.track_actor_task_change'):
            check_attempt(attempt)
        attempt.refresh_from_db()
        # JKL is answer 1 now, not 2 as the stale task object listed it.
        self.assertEqual(json.loads(attempt.state)['solved_indices'], [1])
        self.assertEqual(attempt.task_revision, Task.objects.get(pk=self.task.pk).attempt_revision)

    def test_a_hint_from_a_page_before_the_edit_asks_for_a_reload(self):
        from django.http import QueryDict

        from games.puzzles.salad.puzzle import read_post
        from games.puzzles.salad.rules import hint_word_key

        post = QueryDict(mutable=True)
        post.update({'action': 'hint', 'word_index': '2', 'word_key': hint_word_key('JKL')})
        self.assertEqual(getattr(read_post(post, self.task), 'action', None), 'hint')
        task = self._save_words(WORDS + ['JKL'])
        self.assertEqual(read_post(post, task).status, 'stale_board')
        post['word_index'] = '1'
        self.assertEqual(getattr(read_post(post, task), 'action', None), 'hint')
        # A page from before the key: taken as it is.
        del post['word_key']
        post['word_index'] = '2'
        self.assertEqual(getattr(read_post(post, task), 'action', None), 'hint')


class AuthorSaladSuggestionTests(TestCase):
    def setUp(self):
        _reference_rows()
        self.author = _user('find-author', telegram_user_id=7001)
        self.player = _user('find-player2', telegram_user_id=7002)
        self.offer = create_offer(self.author, kind=WordSaladOffer.KIND_FULL)
        update_offer_content(
            self.offer, theme='Буквы', grid_text=GRID_TEXT, words_text=WORDS[0], rare_words_text='FGH',
        )
        self.task = Task.objects.get(task_group=self.offer.task_group)
        _set_lists(self.task, rare=['FGH'])

    def _propose(self, user=None, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return propose(self.task, user=user or self.player, **kwargs)

    def test_goes_to_the_author_on_the_site_and_in_telegram(self):
        result = self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        self.assertEqual(result['recipient'], S.RECIPIENT_AUTHOR)
        notice = Notification.objects.get(user=self.author, kind='salad.find_suggestion')
        from games.notifications.kinds import get_kind

        message = get_kind('salad.find_suggestion').render_telegram(notice)
        callbacks = [b['callback_data'] for row in message['reply_markup']['inline_keyboard'] for b in row]
        suggestion = SaladFindSuggestion.objects.get()
        self.assertIn('saladfind:near:{}'.format(suggestion.pk), callbacks)
        self.assertIn('saladfind:reject:{}'.format(suggestion.pk), callbacks)
        # The author's page lists it.
        self.client.force_login(self.author)
        page = self.client.get(reverse('ui_create_salad'))
        self.assertEqual([row['word'] for row in page.context['find_suggestions']], ['EFG'])

    def test_title_follows_the_theme_edited_in_the_task(self):
        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        Task.objects.filter(pk=self.task.pk).update(theme='Буквы алфавита')
        suggestion = SaladFindSuggestion.objects.select_related('offer', 'task').get()
        self.assertEqual(suggestion.offer.theme, 'Буквы')
        self.assertEqual(salad_title(suggestion), 'Салатик «Буквы алфавита»')
        # Без темы в задании остаётся тема из предложения.
        suggestion.task.theme = ''
        self.assertEqual(salad_title(suggestion), 'Салатик «Буквы»')

    def test_author_sees_comments_on_the_page_and_in_the_notification(self):
        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        other = _user('find-player3')
        self._propose(user=other, category=S.CATEGORY_RARE, word='EFG', comment='редкое, но по теме')
        notice = Notification.objects.get(user=self.author, kind='salad.find_suggestion')
        from games.notifications.kinds import get_kind

        self.assertIn('«редкое, но по теме»', get_kind('salad.find_suggestion').render(notice)['body'])
        self.client.force_login(self.author)
        page = self.client.get(reverse('ui_create_salad'))
        self.assertEqual(
            page.context['find_suggestions'][0]['comments'],
            [{'category': S.CATEGORY_RARE, 'label': 'Находка вне зачёта', 'text': 'редкое, но по теме'}],
        )

    def test_author_cannot_suggest_for_their_own_salad(self):
        with self.assertRaisesMessage(FindSuggestionError, 'Это ваш салатик'):
            propose(self.task, category=S.CATEGORY_NEAR, path=EFG_PATH, user=self.author)

    def test_author_decides_on_the_site_and_the_offer_follows(self):
        self._propose(category=S.CATEGORY_NEAR, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()
        url = reverse('ui_salad_find_decide', args=[suggestion.pk])
        self.client.force_login(self.player)
        response = self.client.post(url, json.dumps({'decision': 'near'}), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.client.force_login(self.author)
        response = self.client.post(url, json.dumps({'decision': 'near'}), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.near_words_text, 'EFG')
        self.task.refresh_from_db()
        self.assertEqual(parse_task_puzzle(self.task.checker_data, '')[3], ['EFG'])

    def _callback(self, action, suggestion, telegram_user_id, chat_id=None):
        from games.ops.telegram.transport.webhook import _dispatch_update

        update = {'callback_query': {
            'id': 'cb',
            'data': 'saladfind:{}:{}'.format(action, suggestion.pk),
            'from': {'id': telegram_user_id},
            'message': {'message_id': 5, 'chat': {'id': chat_id or telegram_user_id, 'type': 'private'}},
        }}
        with patch('games.ops.telegram.transport.api.answer_callback_query') as answer, \
                patch('games.ops.telegram.transport.api.edit_message_reply_markup') as edit:
            _dispatch_update(update)
        return answer, edit

    def test_telegram_buttons_work_for_the_author_only(self):
        self._propose(category=S.CATEGORY_ANSWER, path=EFG_PATH)
        suggestion = SaladFindSuggestion.objects.get()

        answer, _edit = self._callback('rare', suggestion, 7002)
        self.assertIn('только автор', answer.call_args.args[1])
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, S.STATUS_PENDING)

        # «Ответ» asks first.
        _answer, edit = self._callback('answer', suggestion, 7001)
        confirm = edit.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['callback_data']
        self.assertEqual(confirm, 'saladfind:answerok:{}'.format(suggestion.pk))
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, S.STATUS_PENDING)

        self._callback('answerok', suggestion, 7001)
        suggestion.refresh_from_db()
        self.assertEqual((suggestion.status, suggestion.decided_category), (S.STATUS_APPLIED, S.CATEGORY_ANSWER))
        self.assertEqual(suggestion.decided_by, self.author)
        self.task.refresh_from_db()
        self.assertEqual(parse_task_puzzle(self.task.checker_data, '')[1], WORDS + ['EFG'])

        answer, _edit = self._callback('rare', suggestion, 7001)
        self.assertEqual(answer.call_args.args[1], 'Уже решено')

    def test_other_private_callbacks_stay_admin_only(self):
        from games.ops.telegram.transport.webhook import _dispatch_update

        update = {'callback_query': {
            'id': 'cb', 'data': 'bug:fixed:1', 'from': {'id': 7001},
            'message': {'message_id': 5, 'chat': {'id': 7001, 'type': 'private'}},
        }}
        with patch('games.ops.telegram.transport.api.answer_callback_query') as answer, \
                patch('games.ops.telegram.transport.webhook.handle_callback_query') as handle:
            _dispatch_update(update)
        handle.assert_not_called()
        self.assertEqual(answer.call_args.args[1], 'Admin only')
