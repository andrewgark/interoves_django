# Салатик: правила объясняют кнопку «Показать ненужные буквы».

from django.db import migrations

PAGE_NAME = 'section_tutorial_word_salad'
OLD_TEXT = 'Буквы, которые больше не нужны для оставшихся слов, пропадают с сетки.'
ADDED_TEXT = (
    '\n      Их можно вернуть кнопкой «Показать ненужные буквы» под сеткой '
    'и искать с ними находки, даже когда салатик уже решён.'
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
        ('games', '0341_censorly_offer_withdrawn'),
    ]

    operations = [
        migrations.RunPython(update_tutorial, revert_tutorial),
    ]
