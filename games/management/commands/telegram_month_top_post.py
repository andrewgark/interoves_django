from datetime import date, datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from games.daily.page.section import MOSCOW
from games.ops.telegram.channels.month_top import (
    build_month_top,
    month_key,
    previous_month,
    schedule_month_top,
    send_admin_preview,
)


class Command(BaseCommand):
    help = (
        'Monthly «best players» channel post. preview: send the album to the admin chat; '
        'notice: the same plus the evening-before message with the skip button; '
        'schedule: put the album into the channel\'s «Отложенные». The minute cron '
        '(telegram_game_announcements) runs notice and schedule on its own.'
    )

    def add_arguments(self, parser):
        parser.add_argument('action', choices=('preview', 'notice', 'schedule'))
        parser.add_argument('--month', help='YYYY-MM; default: last month')
        parser.add_argument('--at', help='schedule: HH:MM MSK today instead of the 1st, 16:00')

    def handle(self, *args, **options):
        month = self._month(options['month'])
        action = options['action']
        if action in ('preview', 'notice'):
            ok, message = send_admin_preview(month, notice=action == 'notice')
            if not ok:
                raise CommandError(message)
            self.stdout.write('Sent {} for {}'.format(action, month_key(month)))
            return
        top = build_month_top(month)
        if not top.ready:
            raise CommandError('Monthly tables for {} are not ready'.format(month_key(month)))
        schedule_at = None
        if options['at']:
            clock = datetime.strptime(options['at'], '%H:%M').time()
            schedule_at = datetime.combine(timezone.now().astimezone(MOSCOW).date(), clock, tzinfo=MOSCOW)
        result = schedule_month_top(month, schedule_at=schedule_at, top=top)
        self.stdout.write('Scheduled {}: {}'.format(month_key(month), result))

    @staticmethod
    def _month(raw):
        if not raw:
            return previous_month(timezone.now().astimezone(MOSCOW).date())
        try:
            year, month = (int(part) for part in raw.split('-'))
            return date(year, month, 1)
        except ValueError as exc:
            raise CommandError('--month must be YYYY-MM') from exc
