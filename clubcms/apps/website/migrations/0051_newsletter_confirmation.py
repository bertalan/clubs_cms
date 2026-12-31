"""
Ask for a confirmation of the newsletter addresses.

Going back loses the dates of the confirmations. A second update then treats every
subscriber as not confirmed, with 30 more days.
"""

from datetime import timedelta

from django.db import migrations, models
from django.utils import timezone


def start_the_30_days(apps, schema_editor):
    """Nobody confirmed until now. Who left the newsletter has nothing to confirm."""
    apps.get_model("website", "NewsletterSubscription").objects.filter(
        is_active=True
    ).update(confirm_by=timezone.now() + timedelta(days=30))


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0050_remove_right_to_vote"),
    ]

    operations = [
        migrations.AddField(
            model_name="newslettersubscription",
            name="confirm_by",
            field=models.DateTimeField(
                blank=True,
                help_text="If the address is still not confirmed, the site deletes it.",
                null=True,
                verbose_name="Confirm by",
            ),
        ),
        migrations.AddField(
            model_name="newslettersubscription",
            name="confirmed_at",
            field=models.DateTimeField(
                blank=True,
                help_text="An address without a confirmation receives no newsletter.",
                null=True,
                verbose_name="Confirmed at",
            ),
        ),
        migrations.RunPython(start_the_30_days, migrations.RunPython.noop),
    ]
