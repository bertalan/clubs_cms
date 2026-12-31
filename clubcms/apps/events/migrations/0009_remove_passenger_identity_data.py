"""
The site no longer keeps the tax code and the date of birth of a passenger.

It runs backwards, but the values are lost: the fields come back empty. Only a backup
made before still has them.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0008_late_payments'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='eventregistration',
            name='passenger_birth_date',
        ),
        migrations.RemoveField(
            model_name='eventregistration',
            name='passenger_fiscal_code',
        ),
        migrations.AlterField(
            model_name='eventregistration',
            name='notes',
            field=models.TextField(blank=True, help_text='Written by the registrant: requests for the organizers.', verbose_name='Notes'),
        ),
    ]
