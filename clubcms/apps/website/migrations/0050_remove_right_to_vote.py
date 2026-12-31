"""
A membership plan no longer says who can vote: the club decides that outside the site.

It runs backwards, but the values are lost: every plan comes back without the right.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0046_encrypt_saved_keys'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='product',
            name='grants_vote',
        ),
    ]
