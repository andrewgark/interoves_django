from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import Http404
from django.test import RequestFactory, TestCase

from games.identity.merge.account import _merge_replay_slots
from games.models import (
    Attempt,
    ChainTaskState,
    CheckerType,
    DailySolveTiming,
    Game,
    GameTaskGroup,
    Hint,
    HintAttempt,
    HTMLPage,
    PlayerCompletedGame,
    Profile,
    Project,
    ReplaySlot,
    Task,
    TaskGroup,
    Team,
)
from games.ops.analytics.events import game_instance_id_for_task_group, is_task_group_complete
from games.ops.analytics.identity import stamp_anon_identity
from games.results.sql import get_sql_aggregated_game_actor_rows
from games.site.pages.play.replay import replay_exit
from games.site.session.replay import StaleReplayError, replay_for_request, start_or_reset_replay
from games.site.views.game.attempt import process_send_attempt


class ReplaySlotTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='main', defaults={})
        for name in ('Правила Десяточки', 'Правила турнирного режима', 'Правила тренировочного режима'):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
        CheckerType.objects.get_or_create(pk='equals')
        cls.game = Game.objects.create(id='replay_test', name='Replay', author='t', is_ready=True)
        cls.group = TaskGroup.objects.create(label='replay-test-group')
        GameTaskGroup.objects.create(game=cls.game, task_group=cls.group, number=1, name='1')
        cls.task = Task.objects.create(
            task_group=cls.group, number='1', checker=CheckerType.objects.get(pk='equals'),
            answer='ok', points=10,
        )
        cls.user = User.objects.create_user(username='replay-user', password='x')

    def _request(self):
        request = RequestFactory().post('/replay/')
        SessionMiddleware(lambda _request: None).process_request(request)
        request.session.save()
        return request

    def _official(self):
        Attempt.manager.create(
            user=self.user, game=self.game, task=self.task, text='ok', status='Ok', points=10,
        )
        return PlayerCompletedGame.objects.create(
            user=self.user, game=self.game, task_group=self.group,
            game_kind='replay_test',
            game_instance_id=game_instance_id_for_task_group(self.game, self.group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )

    def test_reset_rotates_one_slot_and_deletes_previous_namespace(self):
        self._official()
        request = self._request()
        first = start_or_reset_replay(
            request=request, game=self.game, task_group=self.group, user=self.user,
        )
        Attempt.manager.create(user=self.user, game=self.game, task=self.task,
                               replay_slot=first, text='old', status='Wrong')
        second = start_or_reset_replay(
            request=request, game=self.game, task_group=self.group, user=self.user,
        )
        self.assertEqual(ReplaySlot.objects.filter(user=self.user).count(), 1)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertFalse(Attempt.manager.get_queryset().filter(replay_slot=second).exists())

    def test_stale_run_is_rejected(self):
        self._official()
        request = self._request()
        slot = start_or_reset_replay(
            request=request, game=self.game, task_group=self.group, user=self.user,
        )
        request.interoves_replay_slot_id = slot.pk
        request.interoves_replay_run_id = str(slot.run_id)
        start_or_reset_replay(
            request=self._request(), game=self.game, task_group=self.group, user=self.user,
        )
        with self.assertRaises(StaleReplayError):
            replay_for_request(
                request=request, game=self.game, task_group=self.group, user=self.user,
            )

    def test_replay_exit_clears_session_and_keeps_slot(self):
        self._official()
        request = self._request()
        slot = start_or_reset_replay(
            request=request, game=self.game, task_group=self.group, user=self.user,
        )
        request.user = self.user
        with patch('games.site.pages.play.replay._get_play_mode', return_value=('personal', 'personal')), \
             patch('games.site.pages.play.replay.has_profile', return_value=True):
            response = replay_exit(request, self.game.id, '1')
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(
            request.session.get('interoves_replay:{}:{}'.format(self.game.pk, self.group.pk))
        )
        self.assertTrue(ReplaySlot.objects.filter(pk=slot.pk).exists())

    def test_team_replays_its_own_solve_outside_a_tournament(self):
        team = Team.objects.create(name='replay-team', visible_name='Replay Team')
        # The completion row is the member's analytics; the team's answers decide.
        Attempt.manager.create(team=team, game=self.game, task=self.task, text='ok', status='Ok')
        slot = start_or_reset_replay(
            request=self._request(), game=self.game, task_group=self.group, team=team,
        )
        self.assertEqual(slot.team, team)

    def test_team_solve_is_not_the_members_personal_play(self):
        # The member who made the team's last move gets the completion row,
        # but personally they have not played: no replay, moves count.
        team = Team.objects.create(name='replay-team-member', visible_name='Member Team')
        Profile.objects.create(user=self.user, team_on=team)
        Attempt.manager.create(team=team, game=self.game, task=self.task, text='ok', status='Ok')
        PlayerCompletedGame.objects.create(
            user=self.user, game=self.game, task_group=self.group,
            game_kind='replay_test',
            game_instance_id=game_instance_id_for_task_group(self.game, self.group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )
        with self.assertRaises(Http404):
            start_or_reset_replay(
                request=self._request(), game=self.game, task_group=self.group, user=self.user,
            )
        request = RequestFactory().post('/send/', {'text': 'ok'})
        request.user = self.user
        SessionMiddleware(lambda _request: None).process_request(request)
        with patch('games.site.views.game.context.game_from_request_for_task', return_value=self.game), \
             patch('games.site.views.game.context.gameplay_play_mode', return_value='personal'):
            result = process_send_attempt(request, self.task.pk)
        self.assertNotIn('error', result, result)
        self.assertTrue(Attempt.manager.filter(
            user=self.user, team__isnull=True, replay_slot__isnull=True, status='Ok',
        ).exists())

    def test_team_has_no_replay_during_a_tournament(self):
        team = Team.objects.create(name='replay-team-live', visible_name='Live Team')
        Attempt.manager.create(team=team, game=self.game, task=self.task, text='ok', status='Ok')
        with patch.object(Game, 'get_current_mode', return_value='tournament'), \
             self.assertRaises(Http404):
            start_or_reset_replay(
                request=self._request(), game=self.game, task_group=self.group, team=team,
            )

    def test_unsolved_team_has_no_replay(self):
        team = Team.objects.create(name='replay-team-wrong', visible_name='Wrong Team')
        Attempt.manager.create(team=team, game=self.game, task=self.task, text='no', status='Wrong')
        with self.assertRaises(Http404):
            start_or_reset_replay(
                request=self._request(), game=self.game, task_group=self.group, team=team,
            )

    def test_normal_submission_after_official_completion_is_replay_required(self):
        anon_key = 'replay-direct-anon'
        PlayerCompletedGame.objects.create(
            anon_key=anon_key,
            game=self.game,
            task_group=self.group,
            game_kind='replay_test',
            game_instance_id=game_instance_id_for_task_group(self.game, self.group),
            result=PlayerCompletedGame.RESULT_SOLVED,
        )
        request = RequestFactory().post('/send/', {'text': 'ok'})
        request.user = AnonymousUser()
        stamp_anon_identity(request, anon_key)
        with patch('games.site.views.game.context.game_from_request_for_task', return_value=self.game), \
             patch('games.site.views.game.context.gameplay_play_mode', return_value='personal'):
            result = process_send_attempt(request, self.task.pk)
        self.assertEqual(result['error'], 'replay_required')
        self.assertFalse(Attempt.manager.filter(anon_key=anon_key).exists())

    def test_task_group_completion_requires_every_task(self):
        second = Task.objects.create(
            task_group=self.group, number='2', checker=CheckerType.objects.get(pk='equals'),
            answer='ok', points=10,
        )
        Attempt.manager.create(
            user=self.user, game=self.game, task=self.task,
            text='ok', status='Ok', points=10,
        )
        self.assertFalse(is_task_group_complete(
            task_group=self.group, game=self.game, user=self.user,
        ))
        Attempt.manager.create(
            user=self.user, game=self.game, task=second,
            text='ok', status='Ok', points=10,
        )
        self.assertTrue(is_task_group_complete(
            task_group=self.group, game=self.game, user=self.user,
        ))

    def test_sql_results_ignore_replay_attempts_and_hints(self):
        slot = ReplaySlot.objects.create(
            user=self.user,
            game=self.game,
            task_group=self.group,
            actor_key='user:{}'.format(self.user.pk),
        )
        Attempt.manager.create(user=self.user, game=self.game, task=self.task,
                               text='official', status='Ok', points=10)
        Attempt.manager.create(user=self.user, game=self.game, task=self.task,
                               replay_slot=slot, text='replay', status='Ok', points=99)
        hint = Hint.objects.create(task=self.task, number='1', points_penalty=5)
        HintAttempt.objects.create(user=self.user, hint=hint, replay_slot=slot, is_real_request=True)
        rows = get_sql_aggregated_game_actor_rows([self.task.pk], game=self.game)
        self.assertEqual(rows[self.task.pk][0][1].get_n_attempts(), 1)
        self.assertEqual(rows[self.task.pk][0][1].get_result_points(), 10)

    def test_account_merge_target_slot_wins_and_source_data_is_cascaded(self):
        source = User.objects.create_user(username='replay-source', password='x')
        target = User.objects.create_user(username='replay-target', password='x')
        target_slot = ReplaySlot.objects.create(
            user=target, game=self.game, task_group=self.group,
            actor_key='user:{}'.format(target.pk),
        )
        source_slot = ReplaySlot.objects.create(
            user=source, game=self.game, task_group=self.group,
            actor_key='user:{}'.format(source.pk),
        )
        hint = Hint.objects.create(task=self.task, number='merge', points_penalty=1)
        Attempt.manager.create(
            user=source, game=self.game, task=self.task, replay_slot=source_slot,
            text='source', status='Wrong', points=0,
        )
        HintAttempt.objects.create(
            user=source, hint=hint, replay_slot=source_slot, is_real_request=True,
        )
        ChainTaskState.objects.create(
            user=source, task=self.task, game=self.game, replay_slot=source_slot,
            game_mode='general', state='source',
        )
        DailySolveTiming.objects.create(
            user=source, game=self.game, task_group=self.group, replay_slot=source_slot,
        )

        _merge_replay_slots(target, source)

        target_slot.refresh_from_db()
        self.assertEqual(ReplaySlot.objects.filter(user=target).count(), 1)
        self.assertFalse(ReplaySlot.objects.filter(pk=source_slot.pk).exists())
        self.assertEqual(Attempt.manager.filter(replay_slot=source_slot).count(), 0)
        self.assertEqual(HintAttempt.objects.filter(replay_slot=source_slot).count(), 0)
        self.assertEqual(ChainTaskState.objects.filter(replay_slot=source_slot).count(), 0)
        self.assertEqual(DailySolveTiming.objects.filter(replay_slot=source_slot).count(), 0)
        self.assertEqual(PlayerCompletedGame.objects.filter(user=self.user).count(), 0)
