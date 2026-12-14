"""Выложить отправленные предложения в Бездну: ``abyss_publish ladder 12 15``.

Для очереди, которая была до кнопки «В Бездну»: у старых сообщений в
админ-чате этой кнопки нет. Как и кнопка, публикует сразу, если автор
согласился на Бездну при отправке, иначе предлагает Бездну автору.
Без ``--apply`` только показывает, что сделает.
"""

from django.core.management.base import BaseCommand, CommandError

from games.abyss.kinds import ABYSS_KINDS, get_kind
from games.abyss.service import AbyssError, publish_offer


class Command(BaseCommand):
    help = 'Publish sent player offers to the Abyss'

    def add_arguments(self, parser):
        parser.add_argument('kind', choices=sorted(ABYSS_KINDS))
        parser.add_argument('offer_ids', nargs='+', type=int)
        parser.add_argument('--note', default='', help='Заметка автору')
        parser.add_argument('--apply', action='store_true', help='Без флага — только показать')

    def handle(self, *args, kind, offer_ids, note, apply, **options):
        model = get_kind(kind).model
        offers = {offer.pk: offer for offer in model.objects.filter(pk__in=offer_ids)}
        missing = [pk for pk in offer_ids if pk not in offers]
        if missing:
            raise CommandError('Нет предложений {}: {}'.format(kind, missing))
        for pk in offer_ids:
            offer = offers[pk]
            if not apply:
                self.stdout.write('{} #{} [{}] — будет выложено'.format(kind, pk, offer.status))
                continue
            try:
                entry = publish_offer(kind, offer, note=note)
            except AbyssError as exc:
                self.stdout.write('{} #{}: {}'.format(kind, pk, exc))
            else:
                done = 'в Бездне' if entry.is_published else 'Бездну предложили автору'
                self.stdout.write('{} #{}: {}'.format(kind, pk, done))
