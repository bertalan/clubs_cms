"""
The day on which the site wrote to a person about the deletion of the account.

Who was already announced has no day here, so the job writes to them and gives them the full
30 days. Going back loses the days of the emails already sent.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0017_remove_birth_place"),
    ]

    operations = [
        migrations.AddField(
            model_name="clubuser",
            name="delete_email_sent_on",
            field=models.DateField(
                blank=True,
                help_text=(
                    "The site deletes nothing before 30 days have passed since this email. "
                    "If the person has no email address, the days count from the notice on "
                    "the home page of the admin."
                ),
                null=True,
                verbose_name="Email about the deletion sent on",
            ),
        ),
        migrations.AlterField(
            model_name="clubuser",
            name="delete_on",
            field=models.DateField(
                blank=True,
                help_text=(
                    "On this day the site deletes the account and the data, because the "
                    "membership ended long ago or never started. To avoid it, renew the "
                    "membership or issue a card."
                ),
                null=True,
                verbose_name="Data deleted on",
            ),
        ),
    ]
