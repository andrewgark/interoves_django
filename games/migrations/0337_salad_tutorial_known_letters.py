# Салатик: правила объясняют буквы, которые открываются сами из алфавитного порядка.

from django.db import migrations

PAGE_NAME = 'section_tutorial_word_salad'
OLD_TEXT = 'Можно открыть букву подсказкой: <strong>−0,5 балла</strong> за букву.'
ADDED_TEXT = (
    '\n      Буквы, которые точно следуют из алфавитного порядка ответов, '
    'открываются сами и <strong>бесплатно</strong>: они подчёркнуты пунктиром.'
)


def update_tutorial(apps, schema_editor):
    HTMLPage = apps.get_model('games', 'HTMLPage')
    for page in HTMLPage.objects.filter(name=PAGE_NAME, html__contains=OLD_TEXT):
        if ADDED_TEXT in page.html:
            continue
        page.html = page.html.replace(OLD_TEXT, OLD_TEXT + ADDED_TEXT)
        page.save(update_fields=['html'])


def revert_tutorial(apps, schema_editor):
    HTMLPage = apps.get_model('games', 'HTMLPage')
    for page in HTMLPage.objects.filter(name=PAGE_NAME, html__contains=ADDED_TEXT):
        page.html = page.html.replace(ADDED_TEXT, '')
        page.save(update_fields=['html'])


class Migration(migrations.Migration):

    dependencies = [
        ('games', '0336_censorly_sense_choice'),
    ]

    operations = [
        migrations.RunPython(update_tutorial, revert_tutorial),
    ]
