"""
The site no longer keeps the tax code, the identity document and the date of birth.

It runs backwards, but the values are lost: the fields come back empty. Only a backup
made before still has them.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('members', '0013_directory_help_text'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='clubuser',
            name='birth_date',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_expiry',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_number',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_type',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='fiscal_code',
        ),
    ]
