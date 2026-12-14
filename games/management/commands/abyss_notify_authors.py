"""Уведомить авторов о Бездне в день запуска: ``abyss_notify_authors --apply``.

Пока Бездна закрыта (ABYSS_PUBLIC выключен), авторам не пишут: ссылка вела
бы в 404. После запуска эта команда отправляет то, что накопилось:
приглашения (``offer.abyss_invite``) и вышедшие задания (``offer.abyss``).
Повторный запуск ничего не дублирует: уведомление одно на задание.
"""

from django.core.management.base import BaseCommand, CommandError

from games.abyss.kinds import get_kind
from games.abyss.models import AbyssEntry
from games.abyss.service import abyss_public

NOTIFICATIONS = {
    AbyssEntry.STATUS_INVITED: 'offer.abyss_invite',
    AbyssEntry.STATUS_PUBLISHED: 'offer.abyss',
}


class Command(BaseCommand):
    help = 'After the Abyss launch, tell authors about invitations and published entries'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Без флага — только показать')

    def handle(self, *args, apply, **options):
        from games.notifications.catalog import notify_offer

        if apply and not abyss_public():
            raise CommandError('Бездна ещё закрыта: сначала включите ABYSS_PUBLIC')
        entries = AbyssEntry.objects.filter(status__in=list(NOTIFICATIONS)).order_by('pk')
        for entry in entries:
            kind = get_kind(entry.kind)
            offer = kind.model.objects.filter(pk=entry.offer_id).first() if kind else None
            if offer is None:
                continue
            notification = NOTIFICATIONS[entry.status]
            if apply:
                notify_offer(notification, kind.key, offer)
            self.stdout.write('{} {} #{} → {}'.format(
                'отправлено' if apply else 'будет', kind.key, offer.pk, notification,
            ))
