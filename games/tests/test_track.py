"""
Tests for WebSocket track groups and deferred channel sends (on_commit).

Integration tests use WebsocketCommunicator + session cookie; TrackGame is async
so InMemoryChannelLayer groups line up with the test event loop.
"""
import asyncio
import time
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from games.models import (
    Attempt,
    CheckerType,
    Game,
    GameTaskGroup,
    Hint,
    HTMLPage,
    Profile,
    Project,
    Registration,
    Task,
    TaskGroup,
    Team,
)
from games.realtime.track_compat import (
    CHANNEL_GROUPS,
    build_event_task_change,
    current_track_seq,
    envelope_track_message,
    game_track_namespace,
    live_page_actor,
    msgpack_safe_keys,
    next_track_seq,
    notify_registered_users_game_lifecycle_changed,
    notify_registered_users_play_access_changed,
    notify_user_after_commit,
    team_track_namespace,
    track_attempt_change,
    track_task_change,
)


def _ensure_reference_rows():
    Project.objects.get_or_create(pk='main', defaults={})
    for name in (
        'Правила Десяточки',
        'Правила турнирного режима',
        'Правила тренировочного режима',
    ):
        HTMLPage.objects.get_or_create(name=name, defaults={'html': ''})
    CheckerType.objects.get_or_create(pk='equals_with_possible_spaces')


def _install_track_game_fixture(target, *, suffix):
    """Attach game/task/team/user for track tests (suffix must be unique per test)."""
    _ensure_reference_rows()
    target.game, _ = Game.objects.get_or_create(
        pk='test_game_track',
        defaults={
            'name': 'Track test',
            'author': 'test',
            'author_extra': '',
            'is_ready': True,
        },
    )
    target.task_group = TaskGroup.objects.create(label='tg-{}'.format(suffix))
    GameTaskGroup.objects.create(
        game=target.game, task_group=target.task_group, number=1, name='tg',
    )
    with patch('games.realtime.track_compat.track_task_change'):
        target.task = Task.objects.create(
            task_group=target.task_group,
            number='1',
            task_type='default',
        )
    target.team = Team.objects.create(
        name='team_track_{}'.format(suffix),
        visible_name='Track tests',
    )
    username = 'track_ws_{}'.format(suffix)
    target.user = User.objects.create_user(username, '{}@example.com'.format(username), 'pw')
    Profile.objects.create(
        user=target.user,
        first_name='T',
        last_name='U',
        team_on=target.team,
    )


class TrackGameFixtureMixin:
    """Shared game / task / team / user for track tests (avoid subclass duplication)."""

    @classmethod
    def setUpTestData(cls):
        _install_track_game_fixture(cls, suffix=cls.__name__)


def _msgpack_redis_roundtrip(message):
    """Как channels_redis MsgPackSerializer: packb + unpackb(strict_map_key=True)."""
    import msgpack

    packed = msgpack.packb(message, use_bin_type=True)
    return msgpack.unpackb(packed, raw=False, strict_map_key=True)


class MsgpackSafeTrackPayloadTests(TestCase):
    def test_unsanitized_int_keys_break_redis_msgpack_unpack(self):
        """Регрессия прод-бага: int keys в update_task_html_new → ValueError на receive."""
        import msgpack

        raw = {
            'type': 'task.changed',
            'task': 6137,
            'by': 'team',
            'update_task_html_new': {6137: '<div id="new-task-6137"></div>'},
        }
        packed = msgpack.packb(raw, use_bin_type=True)
        with self.assertRaises(ValueError) as ctx:
            msgpack.unpackb(packed, raw=False, strict_map_key=True)
        self.assertIn('strict_map_key', str(ctx.exception))

    def test_msgpack_safe_keys_stringifies_int_map_keys(self):
        raw = {
            'type': 'task.changed',
            'update_task_html_new': {6137: '<div id="new-task-6137"></div>'},
            'nested': [{1: 'a'}],
        }
        safe = msgpack_safe_keys(raw)
        self.assertEqual(safe['update_task_html_new']['6137'], raw['update_task_html_new'][6137])
        self.assertEqual(safe['nested'][0]['1'], 'a')
        out = _msgpack_redis_roundtrip(safe)
        self.assertEqual(out['update_task_html_new']['6137'], raw['update_task_html_new'][6137])

    def test_envelope_track_message_sanitizes_int_keys(self):
        body = {
            'type': 'task.changed',
            'task': 42,
            'by': 'team',
            'update_task_html_new': {99: 'html'},
        }
        out = envelope_track_message(body, 'any_game_id')
        self.assertIn('99', out['update_task_html_new'])
        self.assertNotIn(99, out['update_task_html_new'])
        self.assertIn('seq', out)
        self.assertEqual(out['seq_namespace'], 'game:any_game_id')
        # Полный путь envelope → Redis msgpack не должен падать.
        again = _msgpack_redis_roundtrip(out)
        self.assertEqual(again['update_task_html_new']['99'], 'html')

    def test_async_sequence_allocation_is_atomic_and_does_not_block_loop(self):
        from django.core.cache.backends.redis import RedisCache

        import games.realtime.counter as track

        class FakeRedis:
            def __init__(self):
                self.values = {}
                self.lock = asyncio.Lock()
                self.keys = []

            async def incr(self, key):
                self.keys.append(key)
                # Simulate network latency while allowing the event loop to run.
                await asyncio.sleep(0.01)
                async with self.lock:
                    self.values[key] = self.values.get(key, 0) + 1
                    return self.values[key]

        fake = FakeRedis()
        cache = RedisCache('redis://localhost:6379/0', {'KEY_PREFIX': 'test-track'})

        async def run():
            ticker = 0
            finished = asyncio.Event()

            async def tick():
                nonlocal ticker
                while not finished.is_set():
                    ticker += 1
                    await asyncio.sleep(0)

            ticker_task = asyncio.create_task(tick())
            with patch.object(track, 'track_revision_cache', cache), patch.object(
                track, '_async_track_redis_client', return_value=fake,
            ):
                values = await asyncio.gather(*(
                    track.next_track_seq_async('game:concurrent') for _ in range(40)
                ))
                envelope = await track.envelope_track_message_async(
                    {'type': 'task.changed', 'by': 'team'}, 'concurrent',
                )
            finished.set()
            await ticker_task
            expected_key = cache.make_key('track:seq:game:concurrent')
            return values, envelope, ticker, fake.keys, expected_key

        values, envelope, ticker, keys, expected_key = async_to_sync(run)()
        self.assertEqual(sorted(values), list(range(1, 41)))
        self.assertGreater(ticker, 40)
        self.assertEqual(set(keys), {expected_key, cache.make_key('track:seq:game:concurrent')})
        self.assertEqual(envelope['seq_namespace'], 'game:concurrent')
        self.assertEqual(envelope['seq'], 41)

    def test_async_sequence_propagates_redis_timeout(self):
        from django.core.cache.backends.redis import RedisCache

        import games.realtime.counter as track

        class TimeoutRedis:
            async def incr(self, key):
                raise TimeoutError('redis timed out')

        async def run():
            cache = RedisCache('redis://localhost:6379/0', {})
            with patch.object(track, 'track_revision_cache', cache), patch.object(
                track, '_async_track_redis_client', return_value=TimeoutRedis(),
            ):
                with self.assertRaises(TimeoutError):
                    await track.next_track_seq_async('user:timeout')

        async_to_sync(run)()


    def test_async_redis_pool_has_a_per_process_connection_cap(self):
        import games.realtime.counter as track

        async def run():
            loop = asyncio.get_running_loop()
            track._track_redis_clients.pop(loop, None)
            config = {
                'track_revisions': {
                    'BACKEND': 'django.core.cache.backends.redis.RedisCache',
                    'LOCATION': 'redis://localhost:6379/0',
                    'OPTIONS': {'socket_timeout': 0.5},
                },
            }
            with patch.object(track.settings, 'CACHES', config), patch(
                'redis.asyncio.Redis.from_url', return_value=object(),
            ) as from_url:
                track._async_track_redis_client()
                return from_url.call_args.kwargs

        options = async_to_sync(run)()
        self.assertEqual(options['max_connections'], 8)
        self.assertEqual(options['socket_timeout'], 0.5)


@override_settings(DEFER_CHANNEL_BROADCAST=False)
class TrackChannelTests(TrackGameFixtureMixin, TestCase):
    """Синхронная отправка в Channels, чтобы captureOnCommitCallbacks видел group_send сразу."""

    def test_attempt_save_does_not_broadcast_as_admin(self):
        with patch('games.realtime.track_compat.track_task_change') as track:
            Attempt.manager.create(
                task=self.task,
                game=self.game,
                team=self.team,
                text='wrong',
                status='Wrong',
                points=0,
            )
        track.assert_not_called()

    def test_task_save_notifies_after_updated_row_is_persisted(self):
        observed_text = []

        def observe_saved_task(task):
            observed_text.append(Task.objects.get(pk=task.pk).text)

        self.task.text = 'Corrected task text'
        with patch('games.realtime.track_compat.track_task_change', side_effect=observe_saved_task):
            self.task.save(update_fields=['text'])

        self.assertEqual(observed_text, ['Corrected task text'])

    def test_hint_save_notifies_after_updated_row_is_persisted(self):
        with patch('games.realtime.track_compat.track_task_change'):
            hint = Hint.objects.create(task=self.task, number='1', text='Old hint')
        observed_text = []

        def observe_saved_hint(_task):
            observed_text.append(Hint.objects.get(pk=hint.pk).text)

        hint.text = 'Corrected hint text'
        with patch('games.realtime.track_compat.track_task_change', side_effect=observe_saved_hint):
            hint.save(update_fields=['text'])

        self.assertEqual(observed_text, ['Corrected hint text'])

    def test_channel_group_names(self):
        self.assertEqual(CHANNEL_GROUPS['game']('g1'), 'track.game.g1')
        self.assertEqual(
            CHANNEL_GROUPS['game_team']('g1', 42),
            'track.game.g1.team_id.42',
        )
        self.assertEqual(
            CHANNEL_GROUPS['game_team_legacy']('g1', 'abc'),
            'track.game.g1.team.abc',
        )
        # Team primary keys can contain Cyrillic and other Unicode characters.
        # Both the stable and rolling-deploy groups must remain valid Channels
        # names without changing the authoritative team identity.
        unicode_team = Team.objects.create(name='Дно Ручейка')
        stable_group = CHANNEL_GROUPS['game_team']('g1', unicode_team.pk)
        legacy_group = CHANNEL_GROUPS['game_team_legacy'](
            'g1', unicode_team.get_name_hash(),
        )
        self.assertTrue(stable_group.isascii())
        self.assertLess(len(stable_group), 100)
        self.assertTrue(legacy_group.isascii())
        for group in (
            CHANNEL_GROUPS['game']('игра' * 100),
            CHANNEL_GROUPS['game_team']('игра' * 100, 'команда' * 100),
            CHANNEL_GROUPS['game_team_legacy']('игра' * 100, 'f' * 200),
        ):
            self.assertTrue(group.isascii())
            self.assertLess(len(group), 100)
        self.assertEqual(CHANNEL_GROUPS['user'](42), 'track.user.42')

    def test_next_track_seq_monotonic(self):
        from django.core.cache import caches

        ns = 'unit_test_seq_namespace'
        caches['track_revisions'].delete(f'track:seq:{ns}')
        self.assertEqual(next_track_seq(ns), 1)
        self.assertEqual(next_track_seq(ns), 2)

    def test_build_event_task_change_team_with_explicit_html(self):
        event = build_event_task_change(
            self.task,
            team=self.team,
            current_mode='general',
            update_html={'extra': 'x'},
        )
        self.assertEqual(event['type'], 'task.changed')
        self.assertEqual(event['task'], self.task.id)
        self.assertEqual(event['by'], 'team')
        self.assertEqual(event['extra'], 'x')

    def test_build_event_task_change_personal_render_keeps_actor_context(self):
        with patch('games.realtime.broadcast.update_task_html', return_value={'extra': 'x'}) as render:
            event = build_event_task_change(
                self.task,
                user=self.user,
                current_mode='general',
                game=self.game,
            )

        self.assertEqual(event['by'], 'personal')
        self.assertEqual(event['extra'], 'x')
        self.assertEqual(render.call_args.kwargs['user'], self.user)
        self.assertIsNone(render.call_args.args[2])
        self.assertEqual(render.call_args.args[0].get_host(), 'interoves.com')

    def test_live_page_actor_uses_personal_progress_for_section_games(self):
        project, _created = Project.objects.get_or_create(pk='sections')
        game = Game.objects.create(
            pk='section_actor_game',
            name='Section actor',
            author='test',
            author_extra='',
            project=project,
            is_ready=True,
            is_tournament=False,
        )
        team, actor_user = live_page_actor(self.user, {}, game)
        self.assertIsNone(team)
        self.assertEqual(actor_user, self.user)

    def test_live_page_actor_uses_team_for_main_games(self):
        team, actor_user = live_page_actor(self.user, {}, self.game)
        self.assertEqual(team, self.team)
        self.assertIsNone(actor_user)

    def test_build_event_task_change_admin(self):
        event = build_event_task_change(
            self.task,
            team=None,
            update_html={'k': 'v'},
        )
        self.assertEqual(event['by'], 'admin')
        self.assertEqual(event['k'], 'v')

    @override_settings(
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
        DEFER_CHANNEL_BROADCAST=False,
    )
    def test_track_task_change_sends_to_team_group_after_commit(self):
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                track_task_change(
                    self.task,
                    team=self.team,
                    update_html={'stub': True},
                )
        self.assertEqual(layer.group_send.call_count, 2)
        stable_call, legacy_call = layer.group_send.call_args_list
        args = stable_call.args
        self.assertEqual(args[0], CHANNEL_GROUPS['game_team'](self.game.id, self.team.pk))
        self.assertEqual(legacy_call.args[0], CHANNEL_GROUPS['game_team_legacy'](
            self.game.id, self.team.get_name_hash(),
        ))
        self.assertEqual(args[1], legacy_call.args[1])
        self.assertEqual(args[1]['type'], 'task.changed')
        self.assertEqual(args[1]['stub'], True)
        self.assertIn('seq', args[1])
        self.assertEqual(
            args[1]['seq_namespace'],
            team_track_namespace(self.game.id, self.team.pk),
        )
        self.assertIsInstance(args[1]['seq'], int)

    @override_settings(
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
        DEFER_CHANNEL_BROADCAST=False,
    )
    def test_track_task_change_sends_to_game_group_for_admin(self):
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                track_task_change(self.task, update_html={'admin': 1})
        layer.group_send.assert_called_once()
        args, _kwargs = layer.group_send.call_args
        self.assertEqual(args[0], CHANNEL_GROUPS['game'](self.game.id))
        self.assertEqual(args[1]['by'], 'admin')
        self.assertIn('seq', args[1])
        self.assertEqual(args[1]['seq_namespace'], game_track_namespace(self.game.id))

    @override_settings(
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
        DEFER_CHANNEL_BROADCAST=False,
    )
    def test_track_task_change_sends_personal_html_only_to_user_group(self):
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                track_task_change(
                    self.task,
                    user=self.user,
                    update_html={'personal': 1},
                )
        layer.group_send.assert_called_once()
        args, _kwargs = layer.group_send.call_args
        self.assertEqual(
            args[0], CHANNEL_GROUPS['user_game'](self.user.id, self.game.id),
        )
        self.assertEqual(args[1]['by'], 'personal')
        self.assertEqual(args[1]['personal'], 1)
        self.assertEqual(
            args[0],
            CHANNEL_GROUPS['user_game'](self.user.id, self.game.id),
        )
        self.assertEqual(args[1]['game_id'], str(self.game.id))
        self.assertEqual(
            args[1]['seq_namespace'],
            'user:{}:game:{}'.format(self.user.id, self.game.id),
        )

    @override_settings(
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
    )
    def test_notify_user_after_commit_targets_user_group(self):
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                notify_user_after_commit(
                    self.user.id,
                    {
                        'type': 'track.event',
                        'event': 'test.ping',
                    },
                )
        layer.group_send.assert_called_once()
        args, _kwargs = layer.group_send.call_args
        self.assertEqual(args[0], CHANNEL_GROUPS['user'](self.user.id))
        self.assertEqual(args[1]['type'], 'track.event')
        self.assertEqual(args[1]['event'], 'test.ping')
        self.assertIn('seq', args[1])
        self.assertEqual(args[1]['seq_namespace'], 'user:{}'.format(self.user.id))

    def test_track_attempt_change_uses_central_actor_hook(self):
        attempt = Attempt(
            task=self.task,
            game=self.game,
            team=self.team,
            text='pending',
            status='Pending',
        )
        with patch('games.realtime.broadcast.track_task_change') as notify:
            track_attempt_change(attempt, reason='attempt.reviewed')
        notify.assert_called_once_with(
            self.task,
            team=self.team,
            user=None,
            anon_key=None,
            game=self.game,
            reason='attempt.reviewed',
            current_mode=None,
            update_html=None,
            request=None,
        )

    def test_notify_registered_users_play_access_changed_calls_user_notify(self):
        self.game.is_tournament = True
        self.game.is_ready = False
        self.game.is_registrable = True
        self.game.is_playable = True
        self.game.start_time = timezone.now() - timedelta(hours=1)
        self.game.end_time = timezone.now() + timedelta(hours=1)
        self.game.save()
        Registration.objects.create(game=self.game, team=self.team)
        with patch('games.realtime.broadcast.notify_user_after_commit') as m:
            self.game.is_ready = True
            self.game.save()
        self.assertEqual(m.call_count, 1)
        m.reset_mock()
        self.game.save()
        self.assertEqual(m.call_count, 0)

    def test_notify_registered_users_game_lifecycle_started(self):
        self.game.start_time = timezone.now() + timedelta(hours=1)
        self.game.end_time = timezone.now() + timedelta(hours=3)
        self.game.save()
        Registration.objects.create(game=self.game, team=self.team)
        old = Game.objects.get(pk=self.game.id)
        new = Game.objects.get(pk=self.game.id)
        new.start_time = timezone.now() - timedelta(minutes=1)
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with patch('games.realtime.broadcast.notify_user_after_commit') as nu:
                with self.captureOnCommitCallbacks(execute=True):
                    notify_registered_users_game_lifecycle_changed(old, new)
        layer.group_send.assert_called_once()
        args, _kwargs = layer.group_send.call_args
        self.assertEqual(args[0], CHANNEL_GROUPS['game'](self.game.id))
        self.assertEqual(args[1]['type'], 'track.event')
        self.assertEqual(args[1]['event'], 'game.started')
        self.assertEqual(args[1]['payload']['game_id'], self.game.id)
        self.assertIn('seq', args[1])
        nu.assert_called_once()

    def test_notify_registered_users_game_lifecycle_ended(self):
        self.game.start_time = timezone.now() - timedelta(hours=2)
        self.game.end_time = timezone.now() + timedelta(hours=1)
        self.game.save()
        Registration.objects.create(game=self.game, team=self.team)
        old = Game.objects.get(pk=self.game.id)
        new = Game.objects.get(pk=self.game.id)
        new.end_time = timezone.now() - timedelta(minutes=1)
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer):
            with patch('games.realtime.broadcast.notify_user_after_commit') as nu:
                with self.captureOnCommitCallbacks(execute=True):
                    notify_registered_users_game_lifecycle_changed(old, new)
        layer.group_send.assert_called_once()
        args, _kwargs = layer.group_send.call_args
        self.assertEqual(args[1]['event'], 'game.ended')
        nu.assert_called_once()

    def test_notify_registered_users_play_access_changed_unit(self):
        self.game.is_tournament = True
        self.game.is_ready = False
        self.game.is_registrable = True
        self.game.is_playable = True
        self.game.start_time = timezone.now() - timedelta(hours=1)
        self.game.end_time = timezone.now() + timedelta(hours=1)
        self.game.save()
        Registration.objects.create(game=self.game, team=self.team)
        old = Game.objects.get(pk=self.game.id)
        new = Game.objects.get(pk=self.game.id)
        new.is_ready = True
        with patch('games.realtime.broadcast.notify_user_after_commit') as m:
            notify_registered_users_play_access_changed(old, new)
        self.assertEqual(m.call_count, 1)


@override_settings(
    CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    TRACK_WS_IDLE_TIMEOUT=0,
)
class TrackPersonalScopeTests(TrackGameFixtureMixin, TestCase):
    def test_personal_task_events_use_game_scoped_group_and_revision(self):
        """Two game tabs for one account must not share a task revision stream."""
        second_game = Game.objects.create(
            pk='test_game_track_personal_scope',
            name='Personal scope',
            author='test',
            author_extra='',
            is_ready=True,
        )
        GameTaskGroup.objects.create(
            game=second_game, task_group=self.task_group, number=1, name='tg',
        )
        layer = MagicMock()
        layer.group_send = AsyncMock(return_value=None)
        with patch('games.realtime.broadcast.get_channel_layer', return_value=layer), patch(
            'games.realtime.broadcast.settings.DEFER_CHANNEL_BROADCAST', False,
        ):
            with self.captureOnCommitCallbacks(execute=True):
                track_task_change(
                    self.task,
                    user=self.user,
                    update_html={'personal': 1},
                )

        self.assertEqual(layer.group_send.call_count, 2)
        groups = {call.args[0] for call in layer.group_send.call_args_list}
        self.assertEqual(groups, {
            CHANNEL_GROUPS['user_game'](self.user.id, self.game.id),
            CHANNEL_GROUPS['user_game'](self.user.id, second_game.id),
        })
        namespaces = {
            call.args[1]['seq_namespace']
            for call in layer.group_send.call_args_list
        }
        self.assertEqual(namespaces, {
            'user:{}:game:{}'.format(self.user.id, self.game.id),
            'user:{}:game:{}'.format(self.user.id, second_game.id),
        })


class TrackWebsocketIntegrationTests(TransactionTestCase):
    """
    Full ASGI stack: session cookie auth, consumer groups, channel layer delivery.

    TrackGame is an AsyncJsonWebsocketConsumer so group_add runs on the same event
    loop as WebsocketCommunicator + InMemoryChannelLayer in tests.
    TransactionTestCase avoids SQLite "closed database" after async websocket tests.
    """

    def setUp(self):
        _install_track_game_fixture(self, suffix=self._testMethodName)

    def _session_headers(self, user=None):
        client = Client()
        client.force_login(user or self.user)
        session_id = client.cookies[settings.SESSION_COOKIE_NAME].value
        return [
            (b'cookie', f'{settings.SESSION_COOKIE_NAME}={session_id}'.encode()),
            (b'host', b'testserver'),
        ]

    def test_websocket_receives_team_group_message(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _sub = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            self.assertTrue(layer.groups)

            group_name = CHANNEL_GROUPS['game_team'](
                self.game.id,
                self.team.pk,
            )
            await layer.group_send(
                group_name,
                {
                    'type': 'task.changed',
                    'task': self.task.id,
                    'by': 'team',
                    'integration': 'team_group',
                },
            )
            msg = await communicator.receive_json_from(timeout=5)
            assert msg['by'] == 'team'
            assert msg['integration'] == 'team_group'
            assert 'seq' in msg

            await communicator.disconnect()

        async_to_sync(run)()


    def test_project_websocket_route_uses_scoped_game(self):
        from interoves_django.asgi import application

        Project.objects.get_or_create(pk='glowbyte', defaults={})
        scoped_game = Game.objects.create(
            pk='test_game_track_glowbyte',
            name='Track scoped',
            author='test',
            author_extra='',
            is_ready=True,
            project_id='glowbyte',
        )
        GameTaskGroup.objects.create(
            game=scoped_game,
            task_group=self.task_group,
            number=1,
            name='tg',
        )
        headers = self._session_headers()
        path = f'/glowbyte/games/{scoped_game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _sub = await communicator.connect()
            try:
                assert connected
            finally:
                await communicator.disconnect()

        async_to_sync(run)()

    def test_websocket_connects_for_unicode_team_primary_key(self):
        """Transport group names must remain valid for real Cyrillic team IDs."""
        from interoves_django.asgi import application

        unicode_team = Team.objects.create(name='Дно Ручейка')
        unicode_user = User.objects.create_user('track_ws_unicode_team', password='pw')
        Profile.objects.create(
            user=unicode_user,
            first_name='Unicode',
            last_name='Team',
            team_on=unicode_team,
        )
        headers = self._session_headers(unicode_user)
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            self.assertTrue(connected)
            group_name = CHANNEL_GROUPS['game_team'](self.game.id, unicode_team.pk)
            self.assertIn(group_name, get_channel_layer().groups)
            await communicator.disconnect()

        async_to_sync(run)()

    def test_two_teammates_receive_same_team_event(self):
        from interoves_django.asgi import application

        teammate = User.objects.create_user('track_ws_teammate', password='pw')
        Profile.objects.create(
            user=teammate,
            first_name='Team',
            last_name='Mate',
            team_on=self.team,
        )
        first_headers = self._session_headers(self.user)
        second_headers = self._session_headers(teammate)
        path = f'/games/{self.game.id}/track/'

        async def run():
            first = WebsocketCommunicator(application, path, headers=first_headers)
            second = WebsocketCommunicator(application, path, headers=second_headers)
            self.assertTrue((await first.connect())[0])
            self.assertTrue((await second.connect())[0])
            await get_channel_layer().group_send(
                CHANNEL_GROUPS['game_team'](self.game.id, self.team.pk),
                {
                    'type': 'task.changed',
                    'task': self.task.id,
                    'by': 'team',
                    'integration': 'two_teammates',
                },
            )
            first_msg = await first.receive_json_from(timeout=5)
            second_msg = await second.receive_json_from(timeout=5)
            self.assertEqual(first_msg['integration'], 'two_teammates')
            self.assertEqual(second_msg['integration'], 'two_teammates')
            await first.disconnect()
            await second.disconnect()

        async_to_sync(run)()

    def test_websocket_receives_legacy_team_group_during_rolling_deploy(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            await layer.group_send(
                CHANNEL_GROUPS['game_team_legacy'](
                    self.game.id, self.team.get_name_hash(),
                ),
                {
                    'type': 'task.changed',
                    'task': self.task.id,
                    'by': 'team',
                    'integration': 'legacy_team_group',
                },
            )
            msg = await communicator.receive_json_from(timeout=5)
            self.assertEqual(msg['integration'], 'legacy_team_group')
            await communicator.disconnect()

        async_to_sync(run)()

    def test_websocket_receives_game_group_message(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            self.assertTrue(layer.groups)

            group_name = CHANNEL_GROUPS['game'](self.game.id)
            await layer.group_send(
                group_name,
                {
                    'type': 'task.changed',
                    'task': self.task.id,
                    'by': 'team',
                    'integration': 'game_group',
                },
            )
            msg = await communicator.receive_json_from(timeout=5)
            assert msg['integration'] == 'game_group'
            assert 'seq' in msg

            await communicator.disconnect()

        async_to_sync(run)()

    def test_websocket_receives_user_group_message(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            user_group = CHANNEL_GROUPS['user'](self.user.id)
            self.assertIn(user_group, layer.groups)

            await layer.group_send(
                user_group,
                {
                    'type': 'track.event',
                    'event': 'integration.user_group',
                    'payload': {'ok': True},
                },
            )
            msg = await communicator.receive_json_from(timeout=5)
            self.assertEqual(msg['type'], 'track.event')
            self.assertEqual(msg['event'], 'integration.user_group')
            self.assertTrue(msg['payload']['ok'])
            self.assertIn('seq', msg)

            await communicator.disconnect()

        async_to_sync(run)()

    def test_websocket_receives_build_event_task_change_payload(self):
        """
        Same JSON shape as track_task_change → group_send, delivered on one event loop.

        Note: calling track_task_change() from a sync TestCase schedules on_commit,
        then async_to_sync(group_send) from that thread — InMemoryChannelLayer may not
        deliver to a WebsocketCommunicator on another loop. Production uses Redis or a
        single process; the on_commit path is covered by TrackChannelTests.
        """
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected

            def build_event():
                return build_event_task_change(
                    self.task,
                    team=self.team,
                    update_html={'e2e': True},
                )

            event = await database_sync_to_async(build_event)()
            layer = get_channel_layer()
            await layer.group_send(
                CHANNEL_GROUPS['game_team'](self.game.id, self.team.pk),
                event,
            )
            msg = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return msg

        msg = async_to_sync(run)()
        self.assertEqual(msg['type'], 'task.changed')
        self.assertTrue(msg['e2e'])
        self.assertIn('seq', msg)

    def test_websocket_receives_task_html_map_like_production(self):
        """
        Канал /games/<id>/track: payload как после send_attempt (update_task_html_new),
        через envelope (как track_task_change) → group_send → клиент.
        Int keys в map раньше роняли Redis msgpack; envelope обязан их починить.
        """
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'
        tid = self.task.id
        html = f'<article id="new-task-{tid}">ok</article>'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected

            # Как build_event_task_change + update_task_html до фикса ключей (int keys).
            raw_event = {
                'type': 'task.changed',
                'task': tid,
                'by': 'team',
                'update_task_html_new': {tid: html},
            }
            event = envelope_track_message(raw_event, self.game.id)
            # Redis-слой в проде; здесь проверяем и msgpack, и доставку по сокету.
            _msgpack_redis_roundtrip(event)

            layer = get_channel_layer()
            await layer.group_send(
                CHANNEL_GROUPS['game_team'](self.game.id, self.team.pk),
                event,
            )
            msg = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return msg

        msg = async_to_sync(run)()
        self.assertEqual(msg['type'], 'task.changed')
        self.assertEqual(msg['by'], 'team')
        self.assertEqual(msg['task'], tid)
        self.assertIn('seq', msg)
        self.assertEqual(msg['update_task_html_new'][str(tid)], html)

    def test_websocket_connects_without_team(self):
        """Страница анонса тоже ставит data-track-game-id — сокет не должен падать без команды."""
        from interoves_django.asgi import application

        lone = User.objects.create_user('track_no_team', 'track_no_team@example.com', 'pw')
        Profile.objects.create(user=lone, first_name='N', last_name='T', team_on=None)
        client = Client()
        client.force_login(lone)
        headers = [
            (b'cookie', f'{settings.SESSION_COOKIE_NAME}={client.cookies[settings.SESSION_COOKIE_NAME].value}'.encode()),
            (b'host', b'testserver'),
        ]
        path = f'/games/{self.game.id}/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            self.assertIn(CHANNEL_GROUPS['game'](self.game.id), layer.groups)
            self.assertIn(CHANNEL_GROUPS['user'](lone.id), layer.groups)
            await communicator.disconnect()

        async_to_sync(run)()

    def test_websocket_rejects_unknown_or_inaccessible_game(self):
        from interoves_django.asgi import application

        closed_game = Game.objects.create(
            id='closed_track_game',
            name='Closed',
            author='test',
            is_ready=False,
        )
        headers = self._session_headers()

        async def cannot_connect(path):
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            self.assertFalse(connected)

        async_to_sync(cannot_connect)(f'/games/{closed_game.id}/track/')
        async_to_sync(cannot_connect)('/games/missing_track_game/track/')

    def test_user_track_websocket_receives_user_group(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = '/ws/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            user_group = CHANNEL_GROUPS['user'](self.user.id)
            await layer.group_send(
                user_group,
                {
                    'type': 'track.event',
                    'event': 'integration.user_hub',
                    'payload': {'x': 1},
                },
            )
            msg = await communicator.receive_json_from(timeout=5)
            self.assertEqual(msg['type'], 'track.event')
            self.assertEqual(msg['event'], 'integration.user_hub')
            self.assertEqual(msg['payload']['x'], 1)
            self.assertIn('seq', msg)
            await communicator.disconnect()

        async_to_sync(run)()

    def test_user_track_ping_pong(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = '/ws/track/'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            await communicator.send_json_to({'type': 'ping'})
            msg = await communicator.receive_json_from(timeout=5)
            self.assertEqual(msg, {'type': 'pong'})
            await communicator.disconnect()

        async_to_sync(run)()

    def test_game_track_reconnect_detects_missed_team_revision(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/'
        namespace = team_track_namespace(self.game.id, self.team.pk)

        async def baseline():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            await communicator.send_json_to({'type': 'track.sync', 'seen': {}})
            msg = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return msg

        first = async_to_sync(baseline)()
        self.assertEqual(first['type'], 'track.synced')
        self.assertEqual(first['versions'][namespace], current_track_seq(namespace))

        next_track_seq(namespace)

        async def reconnect():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            await communicator.send_json_to({
                'type': 'track.sync',
                'seen': first['versions'],
            })
            msg = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return msg

        second = async_to_sync(reconnect)()
        self.assertEqual(second['type'], 'track.resync_required')
        self.assertEqual(second['missed'][namespace], current_track_seq(namespace))

    @override_settings(TRACK_WS_GROUP_DISCARD_TIMEOUT=0.05, TRACK_WS_IDLE_TIMEOUT=0)
    def test_disconnect_bounded_when_group_discard_hangs(self):
        """Slow Redis group_discard must not block disconnect beyond TRACK_WS_GROUP_DISCARD_TIMEOUT."""
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = '/ws/track/'

        async def slow_discard(group, channel):
            await asyncio.sleep(30)

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            layer = get_channel_layer()
            with patch.object(layer, 'group_discard', side_effect=slow_discard):
                t0 = time.monotonic()
                await communicator.disconnect()
                elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0)

        async_to_sync(run)()


@override_settings(
    CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    TRACK_WS_IDLE_TIMEOUT=0,
)
class TrackWebsocketSecurityRegressionTests(TrackGameFixtureMixin, TransactionTestCase):
    """TransactionTestCase permits DB updates while ASGI uses another thread."""

    def setUp(self):
        super().setUp()
        TrackGameFixtureMixin.setUpTestData.__func__(self.__class__)

    def _session_headers(self):
        client = Client()
        client.force_login(self.user)
        return [
            (b'cookie', f"{settings.SESSION_COOKIE_NAME}={client.cookies[settings.SESSION_COOKIE_NAME].value}".encode()),
            (b'host', b'testserver'),
        ]

    def test_team_socket_closes_after_actor_team_is_revoked(self):
        from interoves_django.asgi import application

        headers = self._session_headers()
        path = f'/games/{self.game.id}/track/?play_mode=team'

        async def run():
            communicator = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await communicator.connect()
            assert connected
            group = CHANNEL_GROUPS['game_team'](self.game.id, self.team.pk)
            self.assertIn(group, get_channel_layer().groups)

            await database_sync_to_async(
                lambda: Profile.objects.get(user_id=self.user.id).remove_team_membership(
                    Team.objects.get(pk=self.team.pk)
                )
            )()
            await communicator.send_json_to({'type': 'ping'})
            close_message = await communicator.receive_output(timeout=5)
            self.assertEqual(close_message['type'], 'websocket.close')
            self.assertEqual(close_message['code'], 4403)

        async_to_sync(run)()

    def test_game_track_reconnect_detects_revision_counter_reset(self):
        import games.realtime.counter as track
        from interoves_django.asgi import application

        headers = self._session_headers()
        namespace = team_track_namespace(self.game.id, self.team.pk)
        track.track_revision_cache.set(f'track:seq:{namespace}', 2, timeout=None)

        async def reconnect():
            communicator = WebsocketCommunicator(
                application,
                f'/games/{self.game.id}/track/',
                headers=headers,
            )
            connected, _ = await communicator.connect()
            assert connected
            await communicator.send_json_to({
                'type': 'track.sync',
                'seen': {namespace: 9},
            })
            message = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return message

        message = async_to_sync(reconnect)()
        self.assertEqual(message['type'], 'track.resync_required')
        self.assertEqual(message['reset'][namespace], 2)


class ChannelBroadcastWorkerConnectionTests(SimpleTestCase):
    def test_pool_thread_recycles_db_connections_around_each_job(self):
        from games.realtime import broadcast

        calls = []

        class Stop(BaseException):
            pass

        jobs = iter([lambda: calls.append('job')])

        def get():
            try:
                return next(jobs)
            except StopIteration:
                raise Stop

        with patch.object(broadcast._channel_broadcast_queue, 'get', side_effect=get), \
                patch.object(broadcast._channel_broadcast_queue, 'task_done'), \
                patch.object(
                    broadcast, 'close_old_connections',
                    side_effect=lambda: calls.append('close'),
                ):
            with self.assertRaises(Stop):
                broadcast._channel_broadcast_worker()
        self.assertEqual(calls, ['close', 'job', 'close'])
