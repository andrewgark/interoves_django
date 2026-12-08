from datetime import datetime
from unittest import mock

from django.test import TestCase

from games.daily.page.section import MOSCOW
from games.daily.registry import get_daily_game
from games.models import Game, GameTaskGroup, Project, Task, TaskGroup
from games.notifications.daily import channel_clock
from games.ops.social.models import SocialQueuePost
from games.ops.telegram.channels import cryptic
from games.ops.telegram.channels.daily_post import load_channel_post, schedule_channel_post


def _msk(*args):
    return datetime(*args, tzinfo=MOSCOW)


class CrypticChannelPostTests(TestCase):
    def setUp(self):
        project, _ = Project.objects.get_or_create(id='sections')
        self.game, _ = Game.objects.update_or_create(
            id='cryptic',
            defaults={
                'name': 'Криптики',
                'project': project,
                'tags': {'cryptic_publish_start': '2026-12-09T00:00:00+03:00'},
            },
        )
        for number, clue, author in (
            ('1', 'Пьяный  мужчина же — сокровище', ''),
            ('2', 'Кот <и> пёс', 'Ира Броварь'),
        ):
            group = TaskGroup.objects.create(label='Криптик {}'.format(number))
            Task.objects.create(
                task_group=group, number='1', text='<p class="cryptic-clue">{}</p>'.format(clue),
                answer='жемчужина', checker_data='жемчужина',
                tags={'cryptic_clue': clue, 'author': author} if author else {'cryptic_clue': clue},
            )
            GameTaskGroup.objects.create(
                game=self.game, task_group=group, number=number, name='Криптик {}'.format(number),
                share_hash='abcdef012345678{}'.format(number),
            )

    def test_today_is_the_cryptic_out_today_and_none_before(self):
        today = cryptic.resolve_today_cryptic(_msk(2026, 12, 9, 0, 15))
        self.assertEqual(today.number, 1)
        self.assertEqual(str(today.cryptic_date), '2026-12-09')
        self.assertTrue(today.play_url.endswith('/cryptic/1/'))
        self.assertTrue(today.screenshot_url.endswith('/cryptic/abcdef0123456781/'))
        self.assertEqual(cryptic.resolve_today_cryptic(_msk(2026, 12, 10, 0, 15)).number, 2)
        self.assertIsNone(cryptic.resolve_today_cryptic(_msk(2026, 12, 8, 23, 50)))

    def test_caption_carries_the_clue_with_its_mask(self):
        caption = cryptic.build_caption(cryptic.resolve_cryptic_by_number(1))
        self.assertIn('<b>Криптик №1</b>', caption)
        self.assertIn('<i>Пьяный мужчина же — сокровище (9)</i>', caption)
        self.assertNotIn('Автор', caption)
        self.assertTrue(caption.endswith('/cryptic/1/'))

    def test_caption_escapes_the_clue_and_names_the_author(self):
        caption = cryptic.build_caption(cryptic.resolve_cryptic_by_number(2))
        self.assertIn('Кот &lt;и&gt; пёс (9)', caption)
        self.assertIn('Автор: Ира Броварь', caption)

    def test_posts_at_2030_msk_on_every_network(self):
        at = cryptic.publish_at_for_date(_msk(2026, 12, 9, 0, 15).date())
        self.assertEqual(at.astimezone(MOSCOW).strftime('%H:%M'), '20:30')
        spec = load_channel_post('cryptic')
        self.assertTrue(spec.other_networks)
        self.assertEqual((spec.prepare_hour, spec.prepare_minute), (0, 15))
        self.assertEqual(get_daily_game('cryptic').channel_post_key, 'cryptic')
        self.assertEqual(channel_clock('cryptic').strftime('%H:%M'), '20:30')

    def test_schedule_queues_other_networks_for_2030(self):
        spec = load_channel_post('cryptic')

        def fake_publish(post, **kwargs):
            SocialQueuePost.objects.filter(pk=post.pk).update(
                telegram_status=SocialQueuePost.STATUS_SCHEDULED,
                telegram_scheduled_for=kwargs.get('schedule_at'),
            )
            return post

        with mock.patch('games.ops.telegram.channels.daily_post.channel_ready', return_value=True), \
                mock.patch('games.ops.telegram.channels.daily_post.publish_telegram', side_effect=fake_publish), \
                mock.patch('games.ops.telegram.channels.daily_post.queue_network') as queue, \
                mock.patch('games.ops.social.models.SocialQueuePost.set_image_bytes'), \
                mock.patch('games.ops.telegram.channels.daily_post.update_claimed_telegram_post', return_value=True):
            spec = spec.__class__(**{**spec.__dict__, 'render': lambda edition: b'png'})
            post = schedule_channel_post(spec, now=_msk(2026, 12, 9, 0, 15), notify_admin=False)
        self.assertEqual(post.source, SocialQueuePost.SOURCE_CRYPTIC)
        self.assertEqual(post.ladder_number, 1)
        self.assertEqual(
            sorted(call.args[1] for call in queue.call_args_list), ['instagram', 'threads', 'twitter'],
        )
        for call in queue.call_args_list:
            self.assertEqual(call.args[2].astimezone(MOSCOW).strftime('%H:%M'), '20:30')
