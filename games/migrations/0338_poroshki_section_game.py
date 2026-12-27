# Раздел «Порошки»: игра (первый порошок — 30 декабря 2026, дату меняет
# support-консоль), группа его редакторов и источник очереди соцсетей.

from django.db import migrations, models

POROSHKI_CONSOLE_GROUP = 'Poroshki'


def add_poroshki(apps, schema_editor):
    Project = apps.get_model('games', 'Project')
    Game = apps.get_model('games', 'Game')
    Group = apps.get_model('auth', 'Group')
    CheckerType = apps.get_model('games', 'CheckerType')

    project, _ = Project.objects.get_or_create(id='sections')
    Game.objects.get_or_create(
        id='poroshki',
        defaults={
            'name': 'Порошки',
            'outside_name': 'Порошки',
            'theme': '',
            'project': project,
            'author': 'Interoves',
            'rules_id': None,
            'tournament_rules_id': None,
            'general_rules_id': None,
            'is_ready': True,
            'is_playable': True,
            'is_tournament': False,
            'requires_ticket': False,
            'tags': {
                'poroshki_publish_start': '2026-12-30',
                'section_description': (
                    'Закончите стишок-порошок: последняя строка из двух слогов рифмуется со второй.'
                ),
            },
        },
    )
    Group.objects.get_or_create(name=POROSHKI_CONSOLE_GROUP)
    CheckerType.objects.get_or_create(id='puzzlehunt')


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('games', '0337_salad_tutorial_known_letters'),
    ]

    operations = [
        migrations.RunPython(add_poroshki, noop),
        migrations.AlterField(
            model_name='socialqueuepost',
            name='source',
            field=models.CharField(choices=[('manual', 'Manual'), ('ladder', 'Ladder'), ('game', 'Game'), ('word_salad', 'Word salad'), ('censorly', 'Censorly'), ('advent', 'Advent'), ('cryptic', 'Cryptic'), ('poroshki', 'Poroshki')], default='manual', max_length=16),
        ),
    ]
