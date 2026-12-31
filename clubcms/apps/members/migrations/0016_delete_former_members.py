"""
The day on which the data of a former member are deleted.

Going back deletes the approved requests that no longer have a person, because the earlier
version cannot hold them, and loses the days already announced.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def delete_requests_without_a_person(apps, schema_editor):
    apps.get_model("members", "MembershipRequest").objects.filter(user=None).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0013_directory_help_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="clubuser",
            name="delete_on",
            field=models.DateField(
                blank=True,
                help_text=(
                    "The membership expired long ago: on this day the site deletes the "
                    "account and the data. To avoid it, renew the membership."
                ),
                null=True,
                verbose_name="Data deleted on",
            ),
        ),
        migrations.AlterField(
            model_name="membershiprequest",
            name="user",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="membership_requests",
                to=settings.AUTH_USER_MODEL,
                verbose_name="User",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, delete_requests_without_a_person),
    ]
