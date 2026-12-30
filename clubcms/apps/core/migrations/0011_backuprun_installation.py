from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0010_backups'),
    ]

    operations = [
        migrations.AddField(
            model_name='backuprun',
            name='installation',
            field=models.CharField(blank=True, editable=False, max_length=20),
        ),
    ]
