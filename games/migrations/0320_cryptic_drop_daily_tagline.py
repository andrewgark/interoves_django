# Подпись раздела «Криптики» теперь одна для карточки на главной и превью
# ссылки (SECTION_HUB_META['cryptic']['description']). Старые подписи
# «… в день» на игре перекрывали её; свою подпись из консоли не трогаем.

from django.db import migrations

OLD_TAGLINES = {
    'Одна хитрая словесная загадка в день',
    'Одна криптозагадка в день',
}


def drop_old_tagline(apps, schema_editor):
    Game = apps.get_model('games', 'Game')
    game = Game.objects.filter(id='cryptic').first()
    if game is None:
        return
    tags = dict(game.tags or {})
    if str(tags.get('section_description') or '').strip() not in OLD_TAGLINES:
        return
    tags.pop('section_description')
    game.tags = tags
    game.save(update_fields=['tags'])


class Migration(migrations.Migration):

    dependencies = [
        ('games', '0319_notificationprefs_daily_prompt'),
    ]

    operations = [
        migrations.RunPython(drop_old_tagline, migrations.RunPython.noop),
    ]
