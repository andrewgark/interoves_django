import json
import os
from datetime import datetime, timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image

from games.daily.catalog.ladder import LADDER_PUBLISH_START_TAG
from games.models import Game, GameTaskGroup, Project, Task, TaskGroup
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels.ladder import (
    build_caption,
    process_ladder_channel_tick,
    publish_at_for_date,
    resolve_today_ladder,
    schedule_ladder_channel_post,
)
from games.tests.test_raddle import PARIS_LADDER


def _tiny_png_bytes(w=40, h=50, color=(20, 40, 60)) -> bytes:
    im = Image.new('RGB', (w, h), color)
    buf = BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


@override_settings(
    TELEGRAM_BOT_TOKEN='test-token',
    TELEGRAM_ADMIN_CHAT_ID='12345',
    TELEGRAM_CHANNEL_CHAT_ID='@interoves',
    TELEGRAM_API_ID=12345,
    TELEGRAM_API_HASH='hash',
    TELEGRAM_USER_SESSION='session-string',
    TELEGRAM_LADDER_SCREENSHOT=False,
    SITE_BASE_URL='https://interoves.com',
)
class LadderChannelScheduleTests(TestCase):
    def setUp(self):
        Project.objects.get_or_create(id='sections')
        self.game, _ = Game.objects.update_or_create(
            id='ladder',
            defaults={
                'name': 'Лесенка',
                'author': 'a',
                'project_id': 'sections',
                'tags': {LADDER_PUBLISH_START_TAG: '2026-07-08T00:00:00+03:00'},
            },
        )
        self.tg = TaskGroup.objects.create(label='ladder-channel-1')
        self.task = Task.objects.create(
            task_group=self.tg,
            number='1',
            task_type='raddle',
            checker_data=json.dumps(PARIS_LADDER, ensure_ascii=False),
            tags={'author': 'Test Author'},
        )
        GameTaskGroup.objects.filter(game=self.game).delete()
        GameTaskGroup.objects.create(
            game=self.game, task_group=self.tg, number='1', name='№1',
        )
        self.now = datetime(2026, 7, 8, 0, 15, tzinfo=ZoneInfo('Europe/Moscow'))

    def test_resolve_today_ladder(self):
        ladder = resolve_today_ladder(self.now)
        self.assertIsNotNone(ladder)
        self.assertEqual(ladder.number, 1)
        self.assertEqual(ladder.task.pk, self.task.pk)
        self.assertIn('/ladder/1/', ladder.play_url)

    def test_publish_at(self):
        at = publish_at_for_date(self.now.date())
        self.assertEqual(at.hour, 16)
        self.assertEqual(at.minute, 30)
        self.assertEqual(str(at.tzinfo), 'Europe/Moscow')

    def test_caption_and_image(self):
        ladder = resolve_today_ladder(self.now)
        caption = build_caption(ladder)
        self.assertIn('Лесенка №1', caption)
        self.assertIn('ПАРИЖ', caption)
        self.assertIn('ДАКАР', caption)
        from games.ops.telegram.images.ladder import render_ladder_teaser_png_pillow
        png = render_ladder_teaser_png_pillow(self.task, ladder_number=1)
        self.assertTrue(png.startswith(b'\x89PNG'))

    def test_custom_title_replaces_from_to_line(self):
        self.task.tags = {'author': 'Test Author', 'title': '100 к 1'}
        self.task.save(update_fields=['tags'])
        caption = build_caption(resolve_today_ladder(self.now))
        self.assertIn('<b>100 к 1</b>', caption)
        self.assertNotIn('От <b>', caption)

    @patch('games.ops.telegram.channels.ladder.send_photo')
    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_schedule_uses_mtproto_schedule_date(self, render_mock, mtproto_mock, admin_photo_mock):
        render_mock.return_value = _tiny_png_bytes(120, 160)
        mtproto_mock.return_value = {'message_id': 42, 'scheduled': True}
        admin_photo_mock.return_value = {'message_id': 1}

        post = schedule_ladder_channel_post(now=self.now, force=True, notify_admin=True)
        self.assertIsNotNone(post)
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_SCHEDULED)
        self.assertEqual(post.telegram_external_id, '42')
        scheduled_msk = post.telegram_scheduled_for.astimezone(ZoneInfo('Europe/Moscow'))
        self.assertEqual(scheduled_msk.hour, 16)
        self.assertEqual(scheduled_msk.minute, 30)
        self.assertEqual(post.source, SocialQueuePost.SOURCE_LADDER)
        self.assertEqual(post.twitter_status, SocialQueuePost.STATUS_QUEUED)
        self.assertEqual(post.instagram_status, SocialQueuePost.STATUS_QUEUED)
        tw_msk = post.twitter_queued_for.astimezone(ZoneInfo('Europe/Moscow'))
        self.assertEqual((tw_msk.hour, tw_msk.minute), (16, 30))
        ig_msk = post.instagram_queued_for.astimezone(ZoneInfo('Europe/Moscow'))
        self.assertEqual((ig_msk.hour, ig_msk.minute), (16, 30))

        kwargs = mtproto_mock.call_args.kwargs
        self.assertEqual(kwargs['chat'], '@interoves')
        self.assertEqual(
            kwargs['schedule_at'].astimezone(ZoneInfo('Europe/Moscow')),
            scheduled_msk,
        )
        self.assertTrue(kwargs['photo_bytes'].startswith(b'\x89PNG'))
        admin_photo_mock.assert_called_once()

        mtproto_mock.reset_mock()
        again = schedule_ladder_channel_post(now=self.now, force=False)
        self.assertEqual(again.pk, post.pk)
        mtproto_mock.assert_not_called()
        self.assertEqual(again.twitter_status, SocialQueuePost.STATUS_QUEUED)
        self.assertEqual(again.instagram_status, SocialQueuePost.STATUS_QUEUED)

    @patch('games.ops.telegram.channels.ladder.send_photo')
    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_tick_only_in_0015_window(self, render_mock, mtproto_mock, _admin_photo_mock):
        render_mock.return_value = _tiny_png_bytes(120, 160)
        mtproto_mock.return_value = {'message_id': 7, 'scheduled': True}
        outside = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        stats = process_ladder_channel_tick(now=outside)
        self.assertEqual(stats['scheduled'], 0)
        mtproto_mock.assert_not_called()

        stats = process_ladder_channel_tick(now=self.now)
        self.assertEqual(stats['scheduled'], 1)
        mtproto_mock.assert_called_once()

    @patch('games.ops.telegram.channels.ladder.send_photo')
    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_parallel_schedule_interleaving_sends_once(
        self, render_mock, mtproto_mock, admin_photo_mock,
    ):
        mtproto_mock.return_value = {'message_id': 71, 'scheduled': True}
        admin_photo_mock.return_value = {'message_id': 1}
        nested_results = []

        def render_with_second_invocation(*args, **kwargs):
            nested_results.append(
                schedule_ladder_channel_post(
                    now=self.now,
                    force=False,
                    notify_admin=True,
                )
            )
            return _tiny_png_bytes(120, 160)

        render_mock.side_effect = render_with_second_invocation
        post = schedule_ladder_channel_post(
            now=self.now,
            force=False,
            notify_admin=True,
        )

        self.assertEqual(len(nested_results), 1)
        self.assertEqual(nested_results[0].pk, post.pk)
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_SCHEDULED)
        render_mock.assert_called_once()
        mtproto_mock.assert_called_once()
        admin_photo_mock.assert_called_once()

    @patch('games.ops.telegram.channels.ladder.send_photo')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_preview_ladder_to_admin(self, render_mock, send_photo_mock):
        from games.ops.telegram.channels.ladder import preview_ladder_to_admin

        render_mock.return_value = _tiny_png_bytes(120, 160)
        send_photo_mock.return_value = {'message_id': 99}
        ok, message = preview_ladder_to_admin(now=self.now)
        self.assertTrue(ok)
        self.assertIn('№1', message)
        kwargs = send_photo_mock.call_args.kwargs
        self.assertEqual(send_photo_mock.call_args.args[0], '12345')
        self.assertTrue(send_photo_mock.call_args.args[1].startswith(b'\x89PNG'))
        self.assertIn('Лесенка №1', kwargs['caption'])

    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png', side_effect=RuntimeError('shot failed'))
    def test_preview_ladder_to_admin_fails_without_real_screenshot(self, _render_mock):
        from games.ops.telegram.channels.ladder import preview_ladder_to_admin

        ok, message = preview_ladder_to_admin(now=self.now)
        self.assertFalse(ok)
        self.assertIn('Ошибка рендера', message)

    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_schedule_refuses_after_1630(self, render_mock, mtproto_mock):
        render_mock.return_value = _tiny_png_bytes(120, 160)
        late = datetime(2026, 7, 8, 19, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        post = schedule_ladder_channel_post(now=late, force=True, notify_admin=False)
        self.assertIsNotNone(post)
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_FAILED)
        self.assertIn('refusing to post immediately', post.telegram_error)
        mtproto_mock.assert_not_called()

    @patch('games.ops.telegram.channels.ladder.send_message')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png', side_effect=RuntimeError('shot failed'))
    def test_schedule_notifies_admin_when_real_screenshot_unavailable(self, _render_mock, admin_message_mock):
        post = schedule_ladder_channel_post(now=self.now, force=True, notify_admin=False)
        self.assertIsNotNone(post)
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_FAILED)
        self.assertIn('ladder №1 screenshot render failed', post.telegram_error)
        self.assertIn('RuntimeError: shot failed', post.telegram_error)
        self.assertIn('fallback_to_pillow=False', post.telegram_error)
        admin_message_mock.assert_called_once()
        self.assertIn('Ошибка создания Telegram-поста', admin_message_mock.call_args.args[1])

    @patch('games.ops.telegram.channels.ladder.send_message')
    @patch.object(SocialQueuePost, 'set_image_bytes', side_effect=PermissionError('S3 denied'))
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png', return_value=_tiny_png_bytes())
    def test_schedule_marks_storage_failure_and_notifies_admin(
        self, _render_mock, _set_image_mock, admin_message_mock,
    ):
        post = schedule_ladder_channel_post(now=self.now, force=True, notify_admin=False)
        self.assertIsNotNone(post)
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_FAILED)
        self.assertIn('stage=prepare_or_publish', post.telegram_error)
        self.assertIn('PermissionError: S3 denied', post.telegram_error)
        admin_message_mock.assert_called_once()

    @patch('games.ops.social.publish.post_tweet_with_image')
    @patch('games.ops.social.publish.twitter_configured', return_value=True)
    @patch('games.ops.social.publish.publish_image_url')
    @patch('games.ops.social.publish.publish_configured', return_value=True)
    @patch('games.ops.telegram.channels.ladder.send_photo')
    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    @patch('games.ops.telegram.channels.ladder.render_ladder_teaser_png')
    def test_queue_then_tick_publishes_x_ig(
        self,
        render_mock,
        mtproto_mock,
        _admin_photo_mock,
        _ig_cfg,
        publish_mock,
        _tw_cfg,
        tweet_mock,
    ):
        from games.ops.social.publish import process_social_queue_tick

        render_mock.return_value = _tiny_png_bytes(120, 160)
        mtproto_mock.return_value = {'message_id': 42, 'scheduled': True}
        tweet_mock.return_value = {'data': {'id': '999888777'}}
        publish_mock.return_value = '17999000111'

        post = schedule_ladder_channel_post(now=self.now, force=True, notify_admin=False)
        self.assertEqual(post.twitter_status, SocialQueuePost.STATUS_QUEUED)
        self.assertEqual(post.instagram_status, SocialQueuePost.STATUS_QUEUED)
        tweet_mock.assert_not_called()
        publish_mock.assert_not_called()

        # Before 16:30 — tick does nothing for these
        noon = datetime(2026, 7, 8, 12, 0, tzinfo=ZoneInfo('Europe/Moscow'))
        process_social_queue_tick(now=noon)
        post.refresh_from_db()
        self.assertEqual(post.twitter_status, SocialQueuePost.STATUS_QUEUED)
        tweet_mock.assert_not_called()

        at_1630 = datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow'))
        process_social_queue_tick(now=at_1630)
        post.refresh_from_db()
        self.assertEqual(post.twitter_status, SocialQueuePost.STATUS_SENT)
        self.assertEqual(post.twitter_external_id, '999888777')
        self.assertEqual(post.instagram_status, SocialQueuePost.STATUS_SENT)
        self.assertEqual(post.instagram_external_id, '17999000111')
        tweet_mock.assert_called_once()
        publish_mock.assert_called_once()
        self.assertIn('/social/queue/{}/instagram.jpg'.format(post.pk), publish_mock.call_args.args[0])


class InstagramJpegRatioTests(TestCase):
    def test_keeps_portrait_45_without_padding(self):
        from games.ops.social.instagram.api import to_instagram_jpeg

        # 1080x1350 = 0.8 = 4:5
        png = _tiny_png_bytes(108, 135)
        jpeg = to_instagram_jpeg(png)
        im = Image.open(BytesIO(jpeg))
        self.assertEqual(im.size, (108, 135))
        self.assertEqual(im.format, 'JPEG')

    def test_pads_when_too_tall(self):
        from games.ops.social.instagram.api import to_instagram_jpeg

        # 100x200 = 0.5 < 0.8 → pad to square
        png = _tiny_png_bytes(100, 200)
        jpeg = to_instagram_jpeg(png)
        im = Image.open(BytesIO(jpeg))
        self.assertEqual(im.size, (200, 200))


@override_settings(
    TELEGRAM_BOT_TOKEN='test-token',
    TELEGRAM_ADMIN_CHAT_ID='12345',
    TELEGRAM_CHANNEL_CHAT_ID='@interoves',
    TELEGRAM_API_ID=12345,
    TELEGRAM_API_HASH='hash',
    TELEGRAM_USER_SESSION='session-string',
    SITE_BASE_URL='https://interoves.com',
)
class SocialPublishRetryTests(TestCase):
    def setUp(self):
        self.post = SocialQueuePost.objects.create(
            source=SocialQueuePost.SOURCE_MANUAL,
            caption='hello <b>world</b>',
        )
        self.post.image.save('t.png', ContentFile(_tiny_png_bytes()), save=True)

    @patch('games.ops.social.publish.post_tweet_with_image')
    @patch('games.ops.social.publish.twitter_configured', return_value=True)
    def test_twitter_idempotent_without_force(self, _cfg, tweet_mock):
        from games.ops.social.publish import publish_twitter

        tweet_mock.return_value = {'data': {'id': '111'}}
        publish_twitter(self.post, force=False)
        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_external_id, '111')
        tweet_mock.reset_mock()
        publish_twitter(self.post, force=False)
        tweet_mock.assert_not_called()
        tweet_mock.return_value = {'data': {'id': '222'}}
        publish_twitter(self.post, force=True)
        tweet_mock.assert_called_once()
        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_external_id, '222')

    @patch('games.ops.social.publish.post_tweet_with_image')
    @patch('games.ops.social.publish.twitter_configured', return_value=True)
    def test_twitter_prefers_compact_social_image(self, _cfg, tweet_mock):
        from games.ops.social.publish import publish_twitter

        compact = _tiny_png_bytes(25, 25, color=(200, 10, 10))
        self.post.social_image.save('compact.png', ContentFile(compact), save=True)
        tweet_mock.return_value = {'data': {'id': 'compact-id'}}

        publish_twitter(self.post)

        self.assertEqual(tweet_mock.call_args.kwargs['image_bytes'], compact)

    @patch('games.ops.social.publish.post_tweet_with_image', side_effect=RuntimeError('x down'))
    @patch('games.ops.social.publish.twitter_configured', return_value=True)
    def test_twitter_failed_publish_counts_attempt(self, _cfg, _tweet_mock):
        from games.ops.social.publish import publish_twitter

        publish_twitter(self.post)

        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_status, SocialQueuePost.STATUS_FAILED)
        self.assertEqual(self.post.twitter_attempts, 1)

    @patch('games.ops.social.publish.connection.close')
    @patch('games.ops.social.publish._publish_one_queued', return_value=True)
    def test_thread_worker_only_wraps_publish_and_closes_connection(
        self, publish_mock, close_mock,
    ):
        from games.ops.social.publish import _publish_one_queued_worker

        self.assertTrue(_publish_one_queued_worker('twitter', self.post.pk))

        publish_mock.assert_called_once_with(
            'twitter',
            self.post.pk,
            telegram_claim_token=None,
        )
        close_mock.assert_called_once_with()

    def test_failed_network_is_requeued_up_to_attempt_limit(self):
        from games.ops.social.publish import SOCIAL_QUEUE_MAX_ATTEMPTS, queue_failed_network_retries

        now = datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow'))
        self.post.twitter_status = SocialQueuePost.STATUS_FAILED
        self.post.twitter_attempts = 1
        self.post.save(update_fields=['twitter_status', 'twitter_attempts'])

        queue_failed_network_retries(self.post, now=now)
        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_status, SocialQueuePost.STATUS_QUEUED)
        self.assertGreater(self.post.twitter_queued_for, now)

        self.post.twitter_status = SocialQueuePost.STATUS_FAILED
        self.post.twitter_attempts = SOCIAL_QUEUE_MAX_ATTEMPTS
        self.post.save(update_fields=['twitter_status', 'twitter_attempts'])
        queue_failed_network_retries(self.post, now=now)
        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_status, SocialQueuePost.STATUS_FAILED)


@override_settings(
    TELEGRAM_CHANNEL_CHAT_ID='@interoves',
    TELEGRAM_API_ID=12345,
    TELEGRAM_API_HASH='hash',
    TELEGRAM_USER_SESSION='session-string',
)
class TelegramForceReplaceTests(TestCase):
    """A forced re-send removes the message it replaces, by the right id space."""

    def setUp(self):
        self.post = SocialQueuePost.objects.create(
            source=SocialQueuePost.SOURCE_CENSORLY,
            caption='new caption',
            telegram_status=SocialQueuePost.STATUS_SCHEDULED,
            telegram_external_id='438',
            telegram_scheduled_for=datetime(2026, 12, 2, 18, 30, tzinfo=ZoneInfo('Europe/Moscow')),
        )
        self.post.image.save('t.png', ContentFile(_tiny_png_bytes()), save=True)
        self.schedule_at = datetime(2026, 12, 2, 18, 30, tzinfo=ZoneInfo('Europe/Moscow'))

    @patch('games.ops.social.publish.schedule_channel_photo_sync', return_value={'message_id': 439})
    @patch('games.ops.social.publish.delete_channel_messages_sync')
    @patch('games.ops.social.publish.delete_scheduled_channel_messages_sync', return_value=1)
    def test_scheduled_post_is_deleted_from_scheduled_queue(self, scheduled_mock, delete_mock, _send):
        from games.ops.social.publish import publish_telegram

        post = publish_telegram(self.post, schedule_at=self.schedule_at, force=True)

        scheduled_mock.assert_called_once_with(chat='@interoves', message_ids=[438])
        delete_mock.assert_not_called()
        self.assertEqual(post.telegram_external_id, '439')
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_SCHEDULED)

    @patch('games.ops.social.publish.schedule_channel_photo_sync', return_value={'message_id': 439})
    @patch('games.ops.social.publish.delete_channel_messages_sync')
    @patch('games.ops.social.publish.delete_scheduled_channel_messages_sync', return_value=0)
    def test_already_published_scheduled_post_is_not_deleted_by_old_id(
        self, scheduled_mock, delete_mock, _send,
    ):
        from games.ops.social.publish import publish_telegram

        with self.assertLogs('application', level='WARNING') as logs:
            publish_telegram(self.post, schedule_at=self.schedule_at, force=True)

        scheduled_mock.assert_called_once()
        delete_mock.assert_not_called()
        self.assertIn('telegram_force_previous_not_scheduled', '\n'.join(logs.output))

    @patch('games.ops.social.publish.schedule_channel_photo_sync', return_value={'message_id': 900})
    @patch('games.ops.social.publish.delete_channel_messages_sync')
    @patch('games.ops.social.publish.delete_scheduled_channel_messages_sync')
    def test_immediately_sent_post_is_deleted_as_published(self, scheduled_mock, delete_mock, _send):
        from games.ops.social.publish import publish_telegram

        self.post.telegram_status = SocialQueuePost.STATUS_SENT
        self.post.telegram_scheduled_for = None
        self.post.save(update_fields=['telegram_status', 'telegram_scheduled_for'])

        post = publish_telegram(self.post, immediate=True, force=True)

        delete_mock.assert_called_once_with(chat='@interoves', message_ids=[438])
        scheduled_mock.assert_not_called()
        self.assertEqual(post.telegram_status, SocialQueuePost.STATUS_SENT)
        self.assertIsNone(post.telegram_scheduled_for)

    def test_transport_deletes_only_ids_still_scheduled(self):
        import asyncio
        from types import SimpleNamespace

        from telethon.tl.functions.messages import (
            DeleteScheduledMessagesRequest,
            GetScheduledMessagesRequest,
        )

        from games.ops.telegram.transport import mtproto

        requests = []

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get_entity(self, chat):
                return 'peer'

            async def __call__(self, request):
                requests.append(request)
                if isinstance(request, GetScheduledMessagesRequest):
                    return SimpleNamespace(messages=[SimpleNamespace(id=438)])
                return None

        with patch.object(mtproto, '_build_client', return_value=FakeClient()):
            removed = asyncio.run(mtproto.delete_scheduled_channel_messages(
                chat='@interoves', message_ids=[438, 500],
            ))

        self.assertEqual(removed, 1)
        deletes = [r for r in requests if isinstance(r, DeleteScheduledMessagesRequest)]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(deletes[0].id, [438])


@override_settings(
    TELEGRAM_BOT_TOKEN='test-token',
    TELEGRAM_ADMIN_CHAT_ID='12345',
    TELEGRAM_CHANNEL_CHAT_ID='@interoves',
    TELEGRAM_API_ID=12345,
    TELEGRAM_API_HASH='hash',
    TELEGRAM_USER_SESSION='session-string',
    SITE_BASE_URL='https://interoves.com',
)
class SocialQueueClaimTests(TestCase):
    def setUp(self):
        self.post = SocialQueuePost.objects.create(
            source=SocialQueuePost.SOURCE_MANUAL,
            caption='claim me',
            twitter_status=SocialQueuePost.STATUS_QUEUED,
            twitter_queued_for=datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow')),
        )
        self.post.image.save('q.png', ContentFile(_tiny_png_bytes()), save=True)

    def test_claim_prevents_second_instance_from_publishing_same_network(self):
        from games.ops.social.publish import _claim_queued_post

        now = datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow'))
        self.assertTrue(_claim_queued_post('twitter', self.post.pk, now))
        self.assertFalse(_claim_queued_post('twitter', self.post.pk, now))
        self.post.refresh_from_db()
        self.assertEqual(self.post.twitter_status, SocialQueuePost.STATUS_PUBLISHING)

    def test_stale_publishing_claim_can_be_retried(self):
        from games.ops.social.publish import QUEUE_CLAIM_TIMEOUT, _claim_queued_post

        now = datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow'))
        SocialQueuePost.objects.filter(pk=self.post.pk).update(
            twitter_status=SocialQueuePost.STATUS_PUBLISHING,
            updated_at=now - QUEUE_CLAIM_TIMEOUT - timedelta(minutes=1),
        )
        self.assertTrue(_claim_queued_post('twitter', self.post.pk, now))


@override_settings(
    TELEGRAM_BOT_TOKEN='test-token',
    TELEGRAM_ADMIN_CHAT_ID='12345',
    TELEGRAM_CHANNEL_CHAT_ID='@interoves',
    TELEGRAM_API_ID=12345,
    TELEGRAM_API_HASH='hash',
    TELEGRAM_USER_SESSION='session-string',
    SITE_BASE_URL='https://interoves.com',
)
class TelegramClaimTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 7, 8, 16, 30, tzinfo=ZoneInfo('Europe/Moscow'))
        self.post = SocialQueuePost.objects.create(
            source=SocialQueuePost.SOURCE_MANUAL,
            caption='telegram claim',
            telegram_status=SocialQueuePost.STATUS_PENDING,
        )
        self.post.image.save('tg-claim.png', ContentFile(_tiny_png_bytes()), save=True)

    def test_old_post_age_does_not_make_fresh_claim_stale(self):
        from games.ops.social.publish import claim_telegram_post

        SocialQueuePost.objects.filter(pk=self.post.pk).update(
            created_at=self.now - timedelta(hours=12),
            updated_at=self.now - timedelta(hours=12),
            telegram_status=SocialQueuePost.STATUS_QUEUED,
            telegram_queued_for=self.now,
        )

        token = claim_telegram_post(
            self.post.pk,
            now=self.now,
            queued_only=True,
        )

        self.assertTrue(token)
        self.assertIsNone(claim_telegram_post(
            self.post.pk,
            now=self.now,
            queued_only=True,
        ))

    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    def test_two_claimers_only_send_once(self, telegram_mock):
        from games.ops.social.publish import claim_telegram_post, publish_telegram

        telegram_mock.return_value = {'message_id': 501, 'scheduled': False}
        first_token = claim_telegram_post(self.post.pk, now=self.now)
        second_token = claim_telegram_post(self.post.pk, now=self.now)

        self.assertTrue(first_token)
        self.assertIsNone(second_token)
        publish_telegram(
            self.post,
            immediate=True,
            claim_token=first_token,
        )
        self.post.refresh_from_db()
        self.assertEqual(self.post.telegram_status, SocialQueuePost.STATUS_SENT)
        self.assertEqual(self.post.telegram_attempts, 1)
        telegram_mock.assert_called_once()

    def test_stale_claim_can_be_reclaimed(self):
        from games.ops.social.publish import QUEUE_CLAIM_TIMEOUT, claim_telegram_post

        token_a = claim_telegram_post(self.post.pk, now=self.now)
        token_b = claim_telegram_post(
            self.post.pk,
            now=self.now + QUEUE_CLAIM_TIMEOUT + timedelta(seconds=1),
        )

        self.assertTrue(token_a)
        self.assertTrue(token_b)
        self.assertNotEqual(token_a, token_b)

    @patch('games.ops.social.publish.schedule_channel_photo_sync')
    def test_queue_tick_discovers_and_reclaims_stale_publish(self, telegram_mock):
        from games.ops.social.publish import QUEUE_CLAIM_TIMEOUT, process_social_queue_tick

        telegram_mock.return_value = {'message_id': 601, 'scheduled': False}
        SocialQueuePost.objects.filter(pk=self.post.pk).update(
            telegram_status=SocialQueuePost.STATUS_PUBLISHING,
            telegram_queued_for=self.now - timedelta(minutes=1),
            telegram_claimed_at=self.now - QUEUE_CLAIM_TIMEOUT - timedelta(seconds=1),
            telegram_claim_token='stale-token',
        )

        stats = process_social_queue_tick(now=self.now)

        self.post.refresh_from_db()
        self.assertEqual(stats['telegram'], 1)
        self.assertEqual(self.post.telegram_status, SocialQueuePost.STATUS_SENT)
        self.assertEqual(self.post.telegram_external_id, '601')
        telegram_mock.assert_called_once()

    def test_fresh_claim_cannot_be_reclaimed(self):
        from games.ops.social.publish import claim_telegram_post

        token_a = claim_telegram_post(self.post.pk, now=self.now)
        token_b = claim_telegram_post(
            self.post.pk,
            now=self.now + timedelta(minutes=1),
        )

        self.assertTrue(token_a)
        self.assertIsNone(token_b)

    def test_recent_failed_claim_waits_for_retry_backoff(self):
        from games.ops.social.publish import SOCIAL_QUEUE_RETRY_DELAY, claim_telegram_post

        SocialQueuePost.objects.filter(pk=self.post.pk).update(
            telegram_status=SocialQueuePost.STATUS_FAILED,
            updated_at=self.now,
        )

        self.assertIsNone(claim_telegram_post(
            self.post.pk,
            now=self.now + SOCIAL_QUEUE_RETRY_DELAY - timedelta(seconds=1),
        ))
        self.assertTrue(claim_telegram_post(
            self.post.pk,
            now=self.now + SOCIAL_QUEUE_RETRY_DELAY,
        ))

    def test_failed_render_attempts_stop_after_retry_limit(self):
        from games.ops.social.publish import (
            SOCIAL_QUEUE_MAX_ATTEMPTS,
            claim_telegram_post,
            complete_telegram_publish,
        )

        for attempt in range(SOCIAL_QUEUE_MAX_ATTEMPTS):
            attempt_at = self.now + (attempt + 1) * timedelta(minutes=6)
            token = claim_telegram_post(
                self.post.pk,
                now=attempt_at,
            )
            self.assertTrue(token)
            self.assertTrue(complete_telegram_publish(
                self.post.pk,
                token,
                status=SocialQueuePost.STATUS_FAILED,
                error='browser unavailable',
                count_attempt=True,
            ))
            SocialQueuePost.objects.filter(pk=self.post.pk).update(updated_at=attempt_at)

        self.assertIsNone(claim_telegram_post(
            self.post.pk,
            now=self.now + timedelta(minutes=30),
        ))

    def test_claim_token_fences_stale_completion(self):
        from games.ops.social.publish import (
            QUEUE_CLAIM_TIMEOUT,
            claim_telegram_post,
            complete_telegram_publish,
        )

        token_a = claim_telegram_post(self.post.pk, now=self.now)
        token_b = claim_telegram_post(
            self.post.pk,
            now=self.now + QUEUE_CLAIM_TIMEOUT + timedelta(seconds=1),
        )

        self.assertFalse(complete_telegram_publish(
            self.post.pk,
            token_a,
            status=SocialQueuePost.STATUS_FAILED,
            error='late worker A',
        ))
        self.post.refresh_from_db()
        self.assertEqual(self.post.telegram_status, SocialQueuePost.STATUS_PUBLISHING)
        self.assertEqual(self.post.telegram_claim_token, token_b)

        self.assertTrue(complete_telegram_publish(
            self.post.pk,
            token_b,
            status=SocialQueuePost.STATUS_SENT,
            external_id='777',
            telegram_at=self.now,
        ))
        self.post.refresh_from_db()
        self.assertEqual(self.post.telegram_status, SocialQueuePost.STATUS_SENT)
        self.assertEqual(self.post.telegram_external_id, '777')
        self.assertEqual(self.post.telegram_claim_token, '')
        self.assertIsNone(self.post.telegram_claimed_at)


class EnsurePlaywrightBrowsersPathTests(TestCase):
    def test_detects_headless_shell_cache(self):
        from games.ops.telegram.images import ladder as li

        with TemporaryDirectory() as directory:
            executable = os.path.join(
                directory,
                'chromium_headless_shell-1243',
                'chrome-headless-shell-linux64',
                'chrome-headless-shell',
            )
            os.makedirs(os.path.dirname(executable))
            with open(executable, 'wb'):
                pass
            os.chmod(executable, 0o755)
            self.assertTrue(li._playwright_cache_has_chromium(directory))

    def test_sets_eb_webapp_cache_when_env_missing(self):
        from games.ops.telegram.images import ladder as li

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('PLAYWRIGHT_BROWSERS_PATH', None)
            with patch.object(li, '_playwright_cache_has_chromium', return_value=True):
                li._ensure_playwright_browsers_path()
            self.assertEqual(
                os.environ.get('PLAYWRIGHT_BROWSERS_PATH'),
                '/home/webapp/.cache/ms-playwright',
            )

    def test_uses_integrations_worker_cache_when_webapp_cache_is_missing(self):
        from games.ops.telegram.images import ladder as li

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('PLAYWRIGHT_BROWSERS_PATH', None)
            with patch.object(
                li,
                '_playwright_cache_has_chromium',
                side_effect=lambda path: path == '/home/app/.cache/ms-playwright',
            ):
                li._ensure_playwright_browsers_path()
            self.assertEqual(
                os.environ.get('PLAYWRIGHT_BROWSERS_PATH'),
                '/home/app/.cache/ms-playwright',
            )

    def test_does_not_override_existing_env(self):
        from games.ops.telegram.images import ladder as li

        with patch.dict(os.environ, {'PLAYWRIGHT_BROWSERS_PATH': '/custom/browsers'}):
            with patch.object(li, '_playwright_cache_has_chromium', return_value=True):
                li._ensure_playwright_browsers_path()
            self.assertEqual(os.environ.get('PLAYWRIGHT_BROWSERS_PATH'), '/custom/browsers')
