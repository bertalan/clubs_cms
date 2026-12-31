"""
Who must still be asked, by email, about requests from people who are not members.

They are the members who offered help before the site had the question. Who starts later
finds it on the page. Going back loses the days of the emails already sent: a new update
would ask again who has not said yes.
"""

from django.db import migrations, models


def ask_the_helpers(apps, schema_editor):
    apps.get_model("members", "ClubUser").objects.filter(
        aid_available=True, aid_open_since=None
    ).update(aid_question_due=True)


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0021_remove_newsletter_note"),
    ]

    operations = [
        migrations.AddField(
            model_name="clubuser",
            name="aid_question_due",
            field=models.BooleanField(db_default=False, default=False, editable=False),
        ),
        migrations.AddField(
            model_name="clubuser",
            name="aid_question_sent_on",
            field=models.DateField(
                blank=True,
                editable=False,
                help_text=(
                    "The site writes only once to who offered help before it had this "
                    "question. No answer means no."
                ),
                null=True,
                verbose_name="Email about people who are not members sent on",
            ),
        ),
        migrations.RunPython(ask_the_helpers, migrations.RunPython.noop),
    ]
