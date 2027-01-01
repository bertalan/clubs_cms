"""
Which payments were made with the test keys.

Stripe says it in the number of the session, so the ones that are there get the mark. PayPal does
not: its older payments count as real. Going back removes the columns.
"""

from django.db import migrations, models


def mark(apps, schema_editor):
    for name in ("LatePayment", "MoneyMovement"):
        apps.get_model("events", name).objects.filter(
            provider="stripe", session_id__startswith="cs_test_"
        ).update(is_test=True)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0018_member_number_in_the_book"),
    ]

    operations = [
        migrations.AddField(
            model_name="latepayment",
            name="is_test",
            field=models.BooleanField(default=False, verbose_name="Made with the test keys"),
        ),
        migrations.AddField(
            model_name="moneymovement",
            name="is_test",
            field=models.BooleanField(default=False, verbose_name="Made with the test keys"),
        ),
        migrations.RunPython(mark, migrations.RunPython.noop),
    ]
