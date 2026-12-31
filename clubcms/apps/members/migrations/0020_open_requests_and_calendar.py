"""
The yes of a helper to requests from people who are not members, off for everybody, and the
number that changes the address of a personal calendar.

Going back loses both: the helpers must say yes again, and the first address of a calendar
works again also if its owner had replaced it.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0016_delete_former_members"),
    ]

    operations = [
        migrations.AddField(
            model_name="clubuser",
            name="aid_open_since",
            field=models.DateField(
                blank=True,
                editable=False,
                help_text=(
                    "Only the member can accept them, in their roadside assistance page. "
                    "Until then only members can ask them for help."
                ),
                null=True,
                verbose_name="Requests from people who are not members",
            ),
        ),
        migrations.AddField(
            model_name="clubuser",
            name="calendar_version",
            field=models.PositiveIntegerField(db_default=0, default=0, editable=False),
        ),
    ]
