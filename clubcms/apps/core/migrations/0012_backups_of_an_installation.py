from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0011_backups'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='backupsettings',
            name='paused_by_restore',
        ),
        migrations.AddField(
            model_name='backuprun',
            name='installation',
            field=models.CharField(blank=True, editable=False, max_length=20),
        ),
    ]
