"""
The site has no field for a tracking code any more: opening a page contacts nobody else.

It runs backwards, but the values are lost: the field comes back empty.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0065_what_the_switches_open'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='sitesettings',
            name='tracking_code',
        ),
    ]
