"""
The day when a person left the newsletter, where it is missing.

The site deletes these addresses some months after that day. For the rows without one the
months start with this update, so nothing disappears at once.
"""

from django.db import migrations
from django.utils import timezone


def write_the_day(apps, schema_editor):
    subscriptions = apps.get_model("website", "NewsletterSubscription").objects
    without_a_day = subscriptions.filter(is_active=False, unsubscribed_at=None)
    # Who still has to confirm a request has not left.
    without_a_day.exclude(confirmed_at=None, confirm_by__isnull=False).update(
        unsubscribed_at=timezone.now()
    )


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0075_menu_and_categories_in_every_language"),
    ]

    operations = [
        # Going back keeps the days: the field was there before.
        migrations.RunPython(write_the_day, migrations.RunPython.noop),
    ]
