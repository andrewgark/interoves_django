import json
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialLogin
from django.contrib.auth.models import User
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.sites.models import Site
from django.db import IntegrityError
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from games.identity.allauth import SocialAccountAdapter
from games.identity.merge.account import (
    PENDING_ACCOUNT_MERGE_SESSION_KEY,
    AccountMergeError,
    build_account_merge_preview,
    merge_accounts,
    reconcile_account_merge,
)
from games.models import (
    AccountMerge,
    AlphabettyPersonalDictWord,
    AnonAccountClaim,
    Attempt,
    BugReport,
    ChainTaskState,
    CheckerType,
    Game,
    Hint,
    HintAttempt,
    HTMLPage,
    Like,
    NextGameVoteEvent,
    PlayerAnalyticsState,
    PlayerCompletedGame,
    PlayerStartedGame,
    Profile,
    ProfileTeamMembership,
    Project,
    Task,
    TaskGroup,
    Team,
    TicketRequest,
)


class AccountMergeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Project.objects.get_or_create(pk='main')
        for name in (
            'Правила Десяточки',
            'Правила турнирного режима',
            'Правила тренировочного режима',
        ):
            HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
        site, _ = Site.objects.get_or_create(
            id=1, defaults={'domain': 'testserver', 'name': 'test'},
        )
        for provider, name in (('google', 'Google'), ('vk', 'VK'), ('yandex', 'Yandex')):
            app, _ = SocialApp.objects.get_or_create(
                provider=provider,
                defaults={'name': name, 'client_id': 'test', 'secret': 'test'},
            )
            app.sites.add(site)
        checker, _ = CheckerType.objects.get_or_create(pk='equals')
        CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')
        cls.game = Game.objects.create(
            id='account_merge_test',
            name='Merge test',
            author='test',
            author_extra='',
            project_id='main',
            is_ready=True,
        )
        cls.task_group = TaskGroup.objects.create(label='account_merge_group')
        with patch('games.realtime.track_compat.track_task_change'):
            cls.task = Task.objects.create(
                task_group=cls.task_group,
                number='1',
                checker=checker,
                answer='ok',
                points=1,
            )
            cls.hint = Hint.objects.create(task=cls.task, number='1', points_penalty=0)

    def setUp(self):
        self.target = User.objects.create_user(
            username='merge-target', email='target@example.com', password='secret',
        )
        self.source = User.objects.create_user(
            username='merge-source', email='source@example.com', password='secret',
        )
        self.target_team = Team.objects.create(name='merge-target-team', project_id='main')
        self.source_team = Team.objects.create(name='merge-source-team', project_id='main')
        Profile.objects.create(
            user=self.target,
            first_name='Target',
            last_name='Person',
            timezone='Asia/Yerevan',
            telegram_handle='target_tg',
            team_on=self.target_team,
        )
        Profile.objects.create(
            user=self.source,
            first_name='Source',
            last_name='Person',
            timezone='Europe/Moscow',
            telegram_handle='source_tg',
            team_on=self.source_team,
        )
        self.google = SocialAccount.objects.create(
            user=self.target, provider='google', uid='google-target',
            extra_data={'email': 'target@example.com'},
        )
        self.vk = SocialAccount.objects.create(
            user=self.source, provider='vk', uid='vk-source',
            extra_data={'screen_name': 'source'},
        )

    def test_connecting_second_social_account_preserves_profile(self):
        SocialAccount.objects.create(
            user=self.target,
            provider='vk',
            uid='vk-target-new',
            extra_data={
                'first_name': 'OAuth',
                'last_name': 'Overwrite',
                'screen_name': 'oauth',
            },
        )

        profile = Profile.objects.get(user=self.target)
        self.assertEqual(profile.first_name, 'Target')
        self.assertEqual(profile.last_name, 'Person')
        self.assertEqual(profile.timezone, 'Asia/Yerevan')
        self.assertEqual(profile.telegram_handle, 'target_tg')
        self.assertEqual(profile.team_on, self.target_team)

    def test_adapter_stashes_merge_when_provider_belongs_to_other_user(self):
        request = RequestFactory().get('/accounts/vk/login/callback/')
        SessionMiddleware(lambda req: None).process_request(request)
        request.session.save()
        request.user = self.target
        sociallogin = SocialLogin(user=self.source, account=self.vk)
        sociallogin.state = {'process': 'connect', 'next': '/profile/'}

        with self.assertRaises(ImmediateHttpResponse) as caught:
            SocialAccountAdapter().pre_social_login(request, sociallogin)

        self.assertEqual(caught.exception.response.url, reverse('ui_account_merge_confirm'))
        pending = request.session[PENDING_ACCOUNT_MERGE_SESSION_KEY]
        self.assertEqual(pending['target_user_id'], self.target.pk)
        self.assertEqual(pending['source_user_id'], self.source.pk)
        self.assertEqual(pending['provider'], 'vk')

    def test_adapter_stashes_telegram_merge_without_connect_process(self):
        telegram = SocialAccount.objects.create(
            user=self.source,
            provider='telegram',
            uid='9455378736856410794',
            extra_data={'id': '313591829', 'preferred_username': 'kontrprimer'},
        )
        request = RequestFactory().get('/accounts/telegram/callback/')
        SessionMiddleware(lambda req: None).process_request(request)
        request.session.save()
        request.user = self.target
        sociallogin = SocialLogin(user=self.source, account=telegram)
        sociallogin.state = {'next': '/profile/'}

        with self.assertRaises(ImmediateHttpResponse) as caught:
            SocialAccountAdapter().pre_social_login(request, sociallogin)

        self.assertEqual(caught.exception.response.url, reverse('ui_account_merge_confirm'))
        pending = request.session[PENDING_ACCOUNT_MERGE_SESSION_KEY]
        self.assertEqual(pending['target_user_id'], self.target.pk)
        self.assertEqual(pending['source_user_id'], self.source.pk)
        self.assertEqual(pending['provider'], 'telegram')
        self.assertEqual(pending['provider_uid'], '9455378736856410794')

    def test_adapter_links_only_unique_verified_email_on_login(self):
        EmailAddress.objects.create(
            user=self.target,
            email='verified@example.com',
            verified=True,
            primary=True,
        )
        sociallogin = SocialLogin(
            user=User(username='temporary', email='verified@example.com'),
            account=SocialAccount(provider='google', uid='new-google'),
            email_addresses=[EmailAddress(email='verified@example.com', verified=True)],
        )
        sociallogin.state = {'process': 'login'}
        request = RequestFactory().get('/')
        request.user = self.source

        with patch.object(sociallogin, 'connect') as connect:
            SocialAccountAdapter().pre_social_login(request, sociallogin)

        connect.assert_called_once_with(request, self.target)

    def test_adapter_does_not_link_unverified_email(self):
        EmailAddress.objects.create(
            user=self.target,
            email='unverified@example.com',
            verified=False,
            primary=True,
        )
        sociallogin = SocialLogin(
            user=User(username='temporary', email='unverified@example.com'),
            account=SocialAccount(provider='google', uid='new-google'),
            email_addresses=[EmailAddress(email='unverified@example.com', verified=False)],
        )
        sociallogin.state = {'process': 'login'}
        request = RequestFactory().get('/')
        request.user = self.source

        with patch.object(sociallogin, 'connect') as connect:
            SocialAccountAdapter().pre_social_login(request, sociallogin)

        connect.assert_not_called()

    def test_merge_moves_data_and_preserves_target_profile(self):
        with patch('games.realtime.track_compat.track_task_change'):
            attempt = Attempt.manager.create(
                user=self.source, task=self.task, game=self.game, text='x', status='Wrong',
            )
        hint_attempt = HintAttempt.objects.create(user=self.source, hint=self.hint)
        Like.manager.create(user=self.target, task=self.task, value=-1)
        Like.manager.create(user=self.source, task=self.task, value=1)
        AlphabettyPersonalDictWord.objects.create(user=self.target, word='СЛОВО')
        AlphabettyPersonalDictWord.objects.create(user=self.source, word='СЛОВО')
        report = BugReport.objects.create(
            user=self.source, task=self.task, game=self.game, text='report',
        )
        claim = AnonAccountClaim.objects.create(
            anon_key='source-claimed-anon', user=self.source,
        )
        EmailAddress.objects.create(
            user=self.target, email='target@example.com', verified=True, primary=True,
        )
        EmailAddress.objects.create(
            user=self.source, email='source@example.com', verified=False, primary=True,
        )

        merge = merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        self.assertIsInstance(merge, AccountMerge)
        self.source.refresh_from_db()
        self.assertFalse(self.source.is_active)
        self.assertFalse(self.source.has_usable_password())
        self.assertEqual(SocialAccount.objects.get(pk=self.vk.pk).user, self.target)
        self.assertEqual(Attempt.manager.get(pk=attempt.pk).user, self.target)
        self.assertEqual(HintAttempt.objects.get(pk=hint_attempt.pk).user, self.target)
        self.assertEqual(BugReport.objects.get(pk=report.pk).user, self.target)
        self.assertEqual(AnonAccountClaim.objects.get(pk=claim.pk).user, self.target)
        self.assertSetEqual(
            set(EmailAddress.objects.filter(user=self.target).values_list('email', flat=True)),
            {'target@example.com', 'source@example.com'},
        )
        self.assertEqual(EmailAddress.objects.filter(user=self.target, primary=True).count(), 1)
        self.assertEqual(Like.manager.filter(user=self.target, task=self.task).count(), 1)
        self.assertEqual(Like.manager.get(user=self.target, task=self.task).value, -1)
        self.assertEqual(
            AlphabettyPersonalDictWord.objects.filter(user=self.target, word='СЛОВО').count(),
            1,
        )

        profile = Profile.objects.get(user=self.target)
        self.assertEqual(profile.first_name, 'Target')
        self.assertEqual(profile.timezone, 'Asia/Yerevan')
        self.assertEqual(profile.telegram_handle, 'target_tg')
        self.assertEqual(profile.team_on, self.target_team)
        self.assertSetEqual(
            set(ProfileTeamMembership.objects.filter(profile=profile).values_list('team_id', flat=True)),
            {self.target_team.pk, self.source_team.pk},
        )
        self.assertFalse(
            ProfileTeamMembership.objects.filter(profile__user=self.source).exists(),
        )

    def test_merge_moves_censorly_offers_to_target(self):
        from games.models import CensorlyOffer, RandomCensorlyGame

        party = RandomCensorlyGame.objects.create(
            wiki_title='Слияние', share_hash='merge0censorly01', task_group=self.task_group,
        )
        offer = CensorlyOffer.objects.create(user=self.source, party=party)

        merge = merge_accounts(
            target_user=self.target, source_user=self.source,
            provider='vk', provider_uid='vk-source',
        )

        offer.refresh_from_db()
        self.assertEqual(offer.user_id, self.target.pk)
        self.assertEqual(merge.summary['censorly_offers'], 1)

    def test_merge_moves_authorship_to_target(self):
        from games.models import GameAuthor

        source_profile = Profile.objects.get(user=self.source)
        target_profile = Profile.objects.get(user=self.target)
        self.task_group.authors.add(source_profile)
        shared = Game.objects.create(id='merge_des1', name='D1', author='t', author_extra='', project_id='main')
        own = Game.objects.create(id='merge_des2', name='D2', author='t', author_extra='', project_id='main')
        GameAuthor.objects.create(game=shared, profile=source_profile)
        GameAuthor.objects.create(game=shared, profile=target_profile)
        GameAuthor.objects.create(game=own, profile=source_profile)

        merge = merge_accounts(
            target_user=self.target, source_user=self.source,
            provider='vk', provider_uid='vk-source',
        )

        self.assertEqual(list(self.task_group.authors.values_list('user_id', flat=True)), [self.target.pk])
        self.assertEqual(
            sorted(GameAuthor.objects.filter(profile=target_profile).values_list('game_id', flat=True)),
            ['merge_des1', 'merge_des2'],
        )
        self.assertFalse(GameAuthor.objects.filter(profile=source_profile).exists())
        self.assertEqual(
            (merge.summary['authored_task_groups'], merge.summary['game_author_grants']), (1, 1),
        )

    def test_repair_command_moves_authorship_left_by_old_merges(self):
        from io import StringIO

        from django.core.management import call_command

        source_profile = Profile.objects.get(user=self.source)
        self.task_group.authors.add(source_profile)
        # Merges before the fix left authorship on the source account.
        with patch('games.identity.merge.account._merge_authorship', return_value=(0, 0)):
            merge_accounts(
                target_user=self.target, source_user=self.source,
                provider='vk', provider_uid='vk-source',
            )
        out = StringIO()
        call_command('repair_merged_authorship', stdout=out)
        self.assertIn('would move (dry run): 1 releases', out.getvalue())
        self.assertEqual(list(self.task_group.authors.values_list('user_id', flat=True)), [self.source.pk])

        call_command('repair_merged_authorship', '--apply', stdout=StringIO())
        self.assertEqual(list(self.task_group.authors.values_list('user_id', flat=True)), [self.target.pk])

    def test_merge_analytics_uses_earlier_complete_provenance_bundles(self):
        now = timezone.now()
        instance_id = '{}:{}'.format(self.game.pk, self.task_group.pk)
        target_start = PlayerStartedGame.objects.create(
            user=self.target,
            game=self.game,
            task_group=self.task_group,
            game_kind='target-start',
            game_instance_id=instance_id,
            public_game_id='target-start-public',
            is_backfilled=False,
            instrumentation_version=2,
        )
        source_start = PlayerStartedGame.objects.create(
            user=self.source,
            game=self.game,
            task_group=self.task_group,
            game_kind='source-start',
            game_instance_id=instance_id,
            public_game_id='source-start-public',
            is_backfilled=True,
            instrumentation_version=None,
        )
        target_completion = PlayerCompletedGame.objects.create(
            user=self.target,
            game=self.game,
            task_group=self.task_group,
            game_kind='target-completion',
            game_instance_id=instance_id,
            public_game_id='target-completion-public',
            result=PlayerCompletedGame.RESULT_SOLVED,
            is_backfilled=False,
            instrumentation_version=2,
        )
        source_completion = PlayerCompletedGame.objects.create(
            user=self.source,
            game=self.game,
            task_group=self.task_group,
            game_kind='source-completion',
            game_instance_id=instance_id,
            public_game_id='source-completion-public',
            result=PlayerCompletedGame.RESULT_FAILED,
            is_backfilled=True,
            instrumentation_version=None,
        )
        PlayerStartedGame.objects.filter(pk=target_start.pk).update(
            started_at=now - timedelta(minutes=5),
        )
        PlayerStartedGame.objects.filter(pk=source_start.pk).update(
            started_at=now - timedelta(minutes=10),
        )
        PlayerCompletedGame.objects.filter(pk=target_completion.pk).update(
            completed_at=now - timedelta(minutes=5),
        )
        PlayerCompletedGame.objects.filter(pk=source_completion.pk).update(
            completed_at=now - timedelta(minutes=10),
        )
        target_state = PlayerAnalyticsState.objects.create(
            user=self.target,
            signup_at=now - timedelta(days=10),
            signup_method='email',
            activated_at=now - timedelta(days=2),
            activation_is_backfilled=False,
        )
        PlayerAnalyticsState.objects.create(
            user=self.source,
            signup_at=now - timedelta(days=5),
            signup_method='vk',
            activated_at=now - timedelta(days=8),
            activation_is_backfilled=True,
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        start = PlayerStartedGame.objects.get(pk=target_start.pk)
        self.assertEqual(start.started_at, now - timedelta(minutes=10))
        self.assertEqual(start.game_kind, 'source-start')
        self.assertTrue(start.is_backfilled)
        self.assertIsNone(start.instrumentation_version)
        completion = PlayerCompletedGame.objects.get(pk=target_completion.pk)
        self.assertEqual(completion.completed_at, now - timedelta(minutes=10))
        self.assertEqual(completion.result, PlayerCompletedGame.RESULT_FAILED)
        self.assertEqual(completion.game_kind, 'source-completion')
        self.assertTrue(completion.is_backfilled)
        self.assertIsNone(completion.instrumentation_version)
        state = PlayerAnalyticsState.objects.get(pk=target_state.pk)
        self.assertEqual(state.signup_at, now - timedelta(days=10))
        self.assertEqual(state.signup_method, 'email')
        self.assertEqual(state.activated_at, now - timedelta(days=8))
        self.assertTrue(state.activation_is_backfilled)

    def test_merge_reconciles_only_source_groups_for_target(self):
        # Reconciling the target's whole history, for every player of each
        # group, kept a production merge in one transaction for 17 minutes.
        target_only_group = TaskGroup.objects.create(label='account_merge_target_only')
        with patch('games.realtime.track_compat.track_task_change'):
            target_only_task = Task.objects.create(
                task_group=target_only_group,
                number='1',
                checker=self.task.checker,
                answer='ok',
                points=1,
            )
            Attempt.manager.create(
                user=self.target, task=target_only_task, game=self.game, text='x', status='Wrong',
            )
            Attempt.manager.create(
                user=self.source, task=self.task, game=self.game, text='x', status='Wrong',
            )

        with patch(
            'games.daily.completion.targeted_completion_reconciliation.reconcile_task_group_actors',
        ) as reconcile:
            merge_accounts(
                target_user=self.target,
                source_user=self.source,
                provider='vk',
                provider_uid='vk-source',
            )

        self.assertEqual(reconcile.call_count, 1)
        kwargs = reconcile.call_args.kwargs
        self.assertEqual(
            (kwargs['game_id'], kwargs['task_group_id']),
            (self.game.pk, self.task_group.pk),
        )
        self.assertEqual(
            kwargs['actor_keys'],
            {(None, self.target.pk, None), (None, self.source.pk, None)},
        )
        self.assertIs(kwargs['include_group_actors'], False)

    def test_merge_commits_move_then_resumes_unfinished_reconcile(self):
        # The move is one transaction; the completion re-check runs per group
        # afterwards and keeps what is left on the merge record.
        second_group = TaskGroup.objects.create(label='account_merge_second')
        with patch('games.realtime.track_compat.track_task_change'):
            second_task = Task.objects.create(
                task_group=second_group,
                number='1',
                checker=self.task.checker,
                answer='ok',
                points=1,
            )
            for task in (self.task, second_task):
                Attempt.manager.create(
                    user=self.source, task=task, game=self.game, text='x', status='Wrong',
                )
        calls = []

        def fail_second(**kwargs):
            calls.append(kwargs['task_group_id'])
            if len(calls) == 2:
                raise RuntimeError('reconcile failed')
            return 0

        path = 'games.daily.completion.targeted_completion_reconciliation.reconcile_task_group_actors'
        with patch(path, side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                merge_accounts(
                    target_user=self.target,
                    source_user=self.source,
                    provider='vk',
                    provider_uid='vk-source',
                )

        merge = AccountMerge.objects.get(source_user_id_snapshot=self.source.pk)
        self.source.refresh_from_db()
        self.assertFalse(self.source.is_active)
        self.assertEqual(Attempt.manager.filter(user=self.target).count(), 2)
        self.assertEqual(merge.reconcile_pairs, [[self.game.pk, calls[1]]])

        with patch(path, return_value=0) as reconcile:
            self.assertEqual(reconcile_account_merge(merge), 1)
            self.assertEqual(reconcile_account_merge(merge), 0)
        self.assertEqual(reconcile.call_args.kwargs['task_group_id'], calls[1])
        merge.refresh_from_db()
        self.assertEqual(merge.reconcile_pairs, [])

    def test_reconcile_without_group_actors_checks_only_named_actor(self):
        from games.daily.completion.targeted_completion_reconciliation import (
            reconcile_task_group_actors,
        )

        with patch('games.realtime.track_compat.track_task_change'):
            for user in (self.target, self.source):
                Attempt.manager.create(
                    user=user, task=self.task, game=self.game, text='x', status='Wrong',
                )
        checked = []

        def record(**kwargs):
            checked.append(kwargs['user'].pk)
            return False

        with patch(
            'games.ops.analytics.events.reconcile_completed_game_after_recheck',
            side_effect=record,
        ):
            reconcile_task_group_actors(
                game_id=self.game.pk,
                task_group_id=self.task_group.pk,
                actor_keys={(None, self.target.pk, None)},
                include_group_actors=False,
            )
            self.assertEqual(checked, [self.target.pk])
            checked.clear()
            reconcile_task_group_actors(
                game_id=self.game.pk,
                task_group_id=self.task_group.pk,
                actor_keys={(None, self.target.pk, None)},
            )
            self.assertCountEqual(checked, [self.target.pk, self.source.pk])

    def test_different_accounts_of_same_provider_block_merge(self):
        SocialAccount.objects.create(
            user=self.source, provider='google', uid='google-source',
        )
        preview = build_account_merge_preview(self.target, self.source)
        self.assertFalse(preview['can_merge'])
        self.assertIn('provider:google', preview['conflicts'])

        with self.assertRaises(AccountMergeError):
            merge_accounts(
                target_user=self.target,
                source_user=self.source,
                provider='vk',
                provider_uid='vk-source',
            )

    @skipUnless(hasattr(Profile, 'telegram_user_id'), 'Telegram identity is not installed')
    def test_different_verified_telegram_identities_block_merge(self):
        target_profile = self.target.profile
        target_profile.telegram_user_id = 1001
        target_profile.telegram_verified = True
        target_profile.save(update_fields=['telegram_user_id', 'telegram_verified'])
        source_profile = self.source.profile
        source_profile.telegram_user_id = 1002
        source_profile.telegram_verified = True
        source_profile.save(update_fields=['telegram_user_id', 'telegram_verified'])

        preview = build_account_merge_preview(self.target, self.source)

        self.assertFalse(preview['can_merge'])
        self.assertIn('telegram_identity_conflict', preview['conflicts'])

    def test_source_telegram_oidc_sub_moves_without_unique_collision(self):
        source_profile = self.source.profile
        source_profile.telegram_oidc_sub = '9455378736856410794'
        source_profile.telegram_user_id = 313591829
        source_profile.telegram_verified = True
        source_profile.save(update_fields=[
            'telegram_oidc_sub', 'telegram_user_id', 'telegram_verified',
        ])
        SocialAccount.objects.create(
            user=self.source,
            provider='telegram',
            uid='9455378736856410794',
            extra_data={'preferred_username': 'kontrprimer'},
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='telegram',
            provider_uid='9455378736856410794',
        )

        target_profile = Profile.objects.get(user=self.target)
        source_profile.refresh_from_db()
        self.assertEqual(target_profile.telegram_oidc_sub, '9455378736856410794')
        self.assertEqual(target_profile.telegram_user_id, 313591829)
        self.assertIsNone(source_profile.telegram_oidc_sub)
        self.assertTrue(
            SocialAccount.objects.filter(
                user=self.target,
                provider='telegram',
                uid='9455378736856410794',
            ).exists()
        )

    def test_telegram_account_merge_keeps_existing_target_oidc_identity(self):
        target_profile = self.target.profile
        target_profile.telegram_oidc_sub = '5437707767813386274'
        target_profile.save(update_fields=['telegram_oidc_sub'])
        telegram_account = SocialAccount.objects.create(
            user=self.source,
            provider='telegram',
            uid='source-telegram-sub',
            extra_data={},
        )
        # Reproduce legacy data where the target profile already owns the
        # OIDC subject before the SocialAccount row is reassigned.
        SocialAccount.objects.filter(pk=telegram_account.pk).update(
            uid='5437707767813386274',
        )
        Profile.objects.filter(user=self.source).update(telegram_oidc_sub=None)

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        self.assertTrue(
            SocialAccount.objects.filter(
                user=self.target,
                provider='telegram',
                uid='5437707767813386274',
            ).exists()
        )
        self.target.profile.refresh_from_db()
        self.assertEqual(self.target.profile.telegram_oidc_sub, '5437707767813386274')

    @skipUnless(hasattr(Profile, 'telegram_user_id'), 'Telegram identity is not installed')
    def test_source_verified_telegram_identity_moves_when_target_has_none(self):
        source_profile = self.source.profile
        source_profile.telegram_user_id = 1002
        source_profile.telegram_username = 'source_verified'
        source_profile.telegram_verified = True
        source_profile.save(update_fields=[
            'telegram_user_id', 'telegram_username', 'telegram_verified',
        ])

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        target_profile = Profile.objects.get(user=self.target)
        source_profile.refresh_from_db()
        self.assertEqual(target_profile.telegram_user_id, 1002)
        self.assertEqual(target_profile.telegram_username, 'source_verified')
        self.assertTrue(target_profile.telegram_verified)
        self.assertIsNone(source_profile.telegram_user_id)
        self.assertFalse(source_profile.telegram_verified)

    def test_merge_reassigns_payment_records_and_invalidates_source_link_tokens(self):
        from django.apps import apps

        try:
            TributePaymentIntent = apps.get_model('games', 'TributePaymentIntent')
            TributePurchase = apps.get_model('games', 'TributePurchase')
            TelegramLinkToken = apps.get_model('games', 'TelegramLinkToken')
        except LookupError:
            self.skipTest('Tribute/Telegram payment models are not installed')
        ticket_request = TicketRequest.objects.create(
            team=self.source_team,
            created_by=self.source,
            money=10,
            tickets=1,
        )
        intent = TributePaymentIntent.objects.create(
            user=self.source,
            team=self.source_team,
            ticket_request=ticket_request,
            telegram_user_id=1002,
            expected_product_id=501,
            expected_amount=1000,
            expected_currency='EUR',
            ticket_type=TributePaymentIntent.TYPE_REGULAR,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        purchase = TributePurchase.objects.create(
            purchase_id='merge-purchase',
            matched_user=self.source,
        )
        TelegramLinkToken.objects.create(
            user=self.source,
            token_hash='source-link-token',
            expires_at=timezone.now() + timedelta(minutes=10),
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        self.assertEqual(TributePaymentIntent.objects.get(pk=intent.pk).user, self.target)
        self.assertEqual(TributePurchase.objects.get(pk=purchase.pk).matched_user, self.target)
        self.assertFalse(TelegramLinkToken.objects.filter(user=self.source).exists())

    def test_merge_reassigns_next_game_vote_event_owner(self):
        event = NextGameVoteEvent.objects.create(
            idempotency_key='merge-vote-event',
            event_name='new_donation',
            result=NextGameVoteEvent.RESULT_COUNTED,
            matched_user=self.source,
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        event.refresh_from_db()
        self.assertEqual(event.matched_user, self.target)

    def test_confirm_view_handles_unexpected_database_conflict(self):
        client = Client()
        client.force_login(self.target)
        session = client.session
        session[PENDING_ACCOUNT_MERGE_SESSION_KEY] = {
            'target_user_id': self.target.pk,
            'source_user_id': self.source.pk,
            'provider': 'vk',
            'provider_uid': 'vk-source',
            'created_at': __import__('time').time(),
            'nonce': 'integrity-nonce',
            'next': '/profile/',
        }
        session.save()

        with patch(
            'games.identity.merge.account_queue.enqueue_account_merge',
            side_effect=IntegrityError('duplicate'),
        ):
            response = client.post(reverse('ui_account_merge_confirm'), {
                'action': 'merge',
                'nonce': 'integrity-nonce',
            })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Не удалось объединить профили')
        self.source.refresh_from_db()
        self.assertTrue(self.source.is_active)

    def test_merge_promotes_shared_verified_email_without_constraint_error(self):
        EmailAddress.objects.create(
            user=self.target, email='shared@example.com', verified=False, primary=True,
        )
        EmailAddress.objects.create(
            user=self.source, email='shared@example.com', verified=True, primary=True,
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        rows = EmailAddress.objects.filter(
            user=self.target, email='shared@example.com',
        )
        self.assertEqual(rows.count(), 1)
        self.assertTrue(rows.get().verified)

    def test_merge_unions_disjoint_replacements_progress(self):
        self.task.task_type = 'replacements_lines'
        self.task.save(update_fields=['task_type'])
        ChainTaskState.objects.create(
            user=self.target,
            task=self.task,
            game=self.game,
            game_mode='general',
            state=json.dumps({'solved_lines': [0], 'total': 1}),
        )
        ChainTaskState.objects.create(
            user=self.source,
            task=self.task,
            game=self.game,
            game_mode='general',
            state=json.dumps({'solved_lines': [1], 'total': 1}),
        )

        merge_accounts(
            target_user=self.target,
            source_user=self.source,
            provider='vk',
            provider_uid='vk-source',
        )

        state = ChainTaskState.objects.get(
            user=self.target, task=self.task, game=self.game, game_mode='general',
        )
        self.assertEqual(json.loads(state.state), {'solved_lines': [0, 1], 'total': 2})
        self.assertFalse(ChainTaskState.objects.filter(user=self.source).exists())

    def test_confirm_view_merges_after_matching_nonce(self):
        client = Client()
        client.force_login(self.target)
        session = client.session
        session[PENDING_ACCOUNT_MERGE_SESSION_KEY] = {
            'target_user_id': self.target.pk,
            'source_user_id': self.source.pk,
            'provider': 'vk',
            'provider_uid': 'vk-source',
            'created_at': __import__('time').time(),
            'nonce': 'merge-nonce',
            'next': '/profile/',
        }
        session.save()

        response = client.post(reverse('ui_account_merge_confirm'), {
            'action': 'merge',
            'nonce': 'merge-nonce',
        })

        self.assertEqual(response.status_code, 302)
        self.assertIn('/profile/merge/status/', response.url)
        self.source.refresh_from_db()
        self.assertTrue(self.source.is_active)
        self.assertNotIn(PENDING_ACCOUNT_MERGE_SESSION_KEY, client.session)

    def test_confirm_view_renders_preview_before_merge(self):
        client = Client()
        client.force_login(self.target)
        session = client.session
        session[PENDING_ACCOUNT_MERGE_SESSION_KEY] = {
            'target_user_id': self.target.pk,
            'source_user_id': self.source.pk,
            'provider': 'vk',
            'provider_uid': 'vk-source',
            'created_at': __import__('time').time(),
            'nonce': 'preview-nonce',
            'next': '/profile/',
        }
        session.save()

        response = client.get(reverse('ui_account_merge_confirm'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Объединить профили?')
        self.assertContains(response, 'Source Person')

    def test_disconnect_keeps_other_login_and_profile(self):
        second = SocialAccount.objects.create(
            user=self.target, provider='vk', uid='vk-target-disconnect',
        )
        client = Client()
        client.force_login(self.target)

        response = client.post(reverse('ui_social_account_disconnect'), {
            'account_id': second.pk,
            'next': '/profile/',
        })

        self.assertRedirects(response, '/profile/', fetch_redirect_response=False)
        self.assertFalse(SocialAccount.objects.filter(pk=second.pk).exists())
        self.assertTrue(SocialAccount.objects.filter(pk=self.google.pk).exists())
        profile = Profile.objects.get(user=self.target)
        self.assertEqual(profile.team_on, self.target_team)
        self.assertEqual(profile.telegram_handle, 'target_tg')

    def test_disconnect_rejects_last_login_method(self):
        client = Client()
        client.force_login(self.target)

        response = client.post(reverse('ui_social_account_disconnect'), {
            'account_id': self.google.pk,
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(SocialAccount.objects.filter(pk=self.google.pk).exists())

    def test_social_login_cancel_and_error_use_local_ui(self):
        client = Client()
        cancelled = client.get(reverse('socialaccount_login_cancelled'))
        error = client.get(reverse('socialaccount_login_error'))

        self.assertEqual(cancelled.status_code, 200)
        self.assertContains(cancelled, 'Вход отменён')
        self.assertEqual(error.status_code, 200)
        self.assertContains(error, 'Не удалось войти')
