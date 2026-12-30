"""Добавить уже заведённым порошкам подсказки со второй буквы.

Новые и пересохранённые в консоли дни получают их сами. Взятые раньше
подсказки остаются теми же строками ``Hint``, баллы за решённое не меняются.

Dry run by default; ``--apply`` writes.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from games.daily.catalog.poroshki import POROSHKI_GAME_ID, sync_poroshok_hints
from games.models import GameTaskGroup, Hint, Task


class Command(BaseCommand):
    help = 'Порошки: подсказки со второй буквы у всех дней раздела'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Записать изменения')

    def handle(self, *args, apply=False, **options):
        for link in GameTaskGroup.objects.filter(game_id=POROSHKI_GAME_ID):
            for task in Task.objects.filter(task_group_id=link.task_group_id, is_removed=False):
                before = Hint.objects.filter(task=task).count()
                if apply:
                    with transaction.atomic():
                        sync_poroshok_hints(task)
                self.stdout.write('{} task {}: hints {} -> {}'.format(
                    link.number, task.pk, before, Hint.objects.filter(task=task).count() if apply else '?',
                ))
        if not apply:
            self.stdout.write('Dry run: добавьте --apply')
