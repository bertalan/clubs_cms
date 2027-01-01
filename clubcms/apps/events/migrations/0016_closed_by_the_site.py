from django.db import migrations, models
from django.utils import timezone


def start_the_days_again(apps, schema_editor):
    """
    From now on the site closes who does not pay in time, and nobody has told these people.

    Without a deadline, the first check after the update gives them all the days and tells
    them. Who chose a bank transfer, and what staff already decide about, stays as it is.
    """
    apps.get_model("events", "EventRegistration").objects.filter(
        status__in=["registered", "confirmed"],
        payment_status="pending",
        payment_provider__in=["", "stripe", "paypal"],
        payment_reference="",
        payment_amount__gt=0,
        payment_expires_at__isnull=False,
        event__start_date__gt=timezone.now(),
    ).update(payment_expires_at=None)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0015_book_of_the_money"),
    ]

    operations = [
        migrations.AddField(
            model_name="eventregistration",
            name="closed_by_site_at",
            field=models.DateTimeField(
                blank=True, editable=False, null=True, verbose_name="Closed by the site on"
            ),
        ),
        migrations.RunPython(start_the_days_again, migrations.RunPython.noop),
    ]
