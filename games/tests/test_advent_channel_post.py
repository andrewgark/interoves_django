from datetime import datetime
from unittest import mock

from django.test import TestCase

from games.daily.page.section import MOSCOW
from games.models import Game, GameTaskGroup, Project, Task, TaskGroup
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels import advent
from games.ops.telegram.channels.daily_post import load_channel_post, schedule_channel_post


def _msk(*args):
    return datetime(*args, tzinfo=MOSCOW)


class AdventChannelPostTests(TestCase):
    def setUp(self):
        project, _ = Project.objects.get_or_create(id='sections')
        self.game, _ = Game.objects.update_or_create(
            id='advent',
            defaults={
                'name': 'New Year Advent Puzzle Hunt',
                'project': project,
                'tags': {
                    'advent_publish_start': '2026-12-01T00:00:00+03:00',
                    'advent_end_date': '2026-12-25',
                },
            },
        )
        for number, name in (('1', 'Day 1: Red flags'), ('6', 'Day 6: Rainbow (META)')):
            group = TaskGroup.objects.create(label=name)
            Task.objects.create(task_group=group, number='1', text='<p>puzzle</p>')
            GameTaskGroup.objects.create(
                game=self.game, task_group=group, number=number, name=name,
                share_hash='abcdef012345678{}'.format(number),
            )

    def test_today_is_the_day_out_today_and_none_before_or_after(self):
        today = advent.resolve_today_advent(_msk(2026, 12, 1, 0, 15))
        self.assertEqual(today.number, 1)
        self.assertEqual(str(today.edition_date), '2026-12-01')
        self.assertTrue(today.play_url.endswith('/advent/1/'))
        self.assertTrue(today.screenshot_url.endswith('/advent/abcdef0123456781/'))
        self.assertIsNone(advent.resolve_today_advent(_msk(2026, 11, 30, 23, 50)))
        self.assertIsNone(advent.resolve_today_advent(_msk(2026, 12, 26, 0, 15)))

    def test_caption_is_english_with_the_title_and_the_link(self):
        edition = advent.resolve_advent_by_number(6)
        caption = advent.build_caption(edition)
        self.assertIn('Advent Puzzle Hunt, Day 6', caption)
        self.assertIn('<b>Rainbow (META)</b>', caption)
        self.assertNotIn('Day 6: Rainbow', caption)
        self.assertTrue(caption.endswith('/advent/6/'))

    def test_posts_at_1330_yerevan(self):
        at = advent.publish_at_for_date(_msk(2026, 12, 1, 0, 15).date())
        self.assertEqual(at.astimezone(MOSCOW).strftime('%H:%M'), '12:30')
        self.assertEqual(at.utcoffset().total_seconds(), 3 * 3600)

    def test_registered_in_the_daily_tick_and_telegram_only(self):
        spec = load_channel_post('advent')
        self.assertFalse(spec.other_networks)
        self.assertEqual((spec.prepare_hour, spec.prepare_minute), (0, 15))

    def test_schedule_does_not_queue_other_networks(self):
        spec = load_channel_post('advent')

        def fake_publish(post, **kwargs):
            SocialQueuePost.objects.filter(pk=post.pk).update(
                telegram_status=SocialQueuePost.STATUS_SCHEDULED,
            )
            return post

        with mock.patch.object(advent, 'render_advent_teaser_png', return_value=b'png'), \
                mock.patch('games.ops.telegram.channels.daily_post.channel_ready', return_value=True), \
                mock.patch('games.ops.telegram.channels.daily_post.publish_telegram', side_effect=fake_publish), \
                mock.patch('games.ops.telegram.channels.daily_post.queue_network') as queue, \
                mock.patch('games.ops.social.models.SocialQueuePost.set_image_bytes'), \
                mock.patch('games.ops.telegram.channels.daily_post.update_claimed_telegram_post', return_value=True):
            spec = spec.__class__(**{**spec.__dict__, 'render': lambda edition: b'png'})
            post = schedule_channel_post(spec, now=_msk(2026, 12, 1, 0, 15), notify_admin=False)
        self.assertEqual(post.source, SocialQueuePost.SOURCE_ADVENT)
        self.assertEqual(post.ladder_number, 1)
        queue.assert_not_called()
