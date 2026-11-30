# Задание адвент-календаря стоит 10 баллов вместо 1.
#
# Баллы попытки записываются при ответе (оценка чекера × баллы задания),
# поэтому уже засчитанные попытки и штрафы подсказок умножаются на 10 вместе
# с днями, а результаты адвента помечаются на полный пересчёт.

from decimal import Decimal

from django.db import migrations
from django.db.models import F

OLD, NEW = Decimal('1'), Decimal('10')


def _advent_tasks(apps):
    GameTaskGroup = apps.get_model('games', 'GameTaskGroup')
    Task = apps.get_model('games', 'Task')
    group_ids = list(
        GameTaskGroup.objects.filter(game_id='advent').values_list('task_group_id', flat=True)
    )
    return group_ids, Task.objects.filter(task_group_id__in=group_ids)


def scale(apps, schema_editor, old=OLD, new=NEW):
    TaskGroup = apps.get_model('games', 'TaskGroup')
    Attempt = apps.get_model('games', 'Attempt')
    Hint = apps.get_model('games', 'Hint')
    State = apps.get_model('games', 'DailyResultProjectionState')
    group_ids, tasks = _advent_tasks(apps)
    task_ids = list(tasks.filter(points=old).values_list('pk', flat=True))
    if not task_ids:
        return
    factor = new / old
    tasks.filter(pk__in=task_ids).update(points=new)
    TaskGroup.objects.filter(pk__in=group_ids, points=old).update(points=new)
    Attempt._default_manager.filter(task_id__in=task_ids, points__gt=0).update(points=F('points') * factor)
    Hint.objects.filter(task_id__in=task_ids, points_penalty__gt=0).update(
        points_penalty=F('points_penalty') * factor,
    )
    State.objects.filter(game_id='advent', task_group_id__in=group_ids).update(
        source_revision=F('source_revision') + 1, is_valid=False, full_refresh_required=True,
    )


def unscale(apps, schema_editor):
    scale(apps, schema_editor, old=NEW, new=OLD)


class Migration(migrations.Migration):

    dependencies = [
        ('games', '0316_cryptic_offer'),
    ]

    operations = [
        migrations.RunPython(scale, unscale),
    ]
