from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('games', '0320_cryptic_drop_daily_tagline'),
    ]

    operations = [
        migrations.AlterField(
            model_name='socialqueuepost',
            name='source',
            field=models.CharField(choices=[('manual', 'Manual'), ('ladder', 'Ladder'), ('game', 'Game'), ('word_salad', 'Word salad'), ('censorly', 'Censorly'), ('advent', 'Advent'), ('cryptic', 'Cryptic')], default='manual', max_length=16),
        ),
    ]
