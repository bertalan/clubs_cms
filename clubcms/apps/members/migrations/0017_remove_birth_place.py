"""
The site no longer keeps the place of birth.

It runs backwards, but the values are lost: the field comes back empty. Only a backup made
before still has them.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0016_delete_former_members"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="clubuser",
            name="birth_place",
        ),
    ]
