"""
The number of the membership card in the book of the money.

The rows that are there get it if the member still has an account: of the others nobody knows it.
Going back removes the column.
"""

from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def fill(apps, schema_editor):
    Registration = apps.get_model("events", "EventRegistration")
    Movement = apps.get_model("events", "MoneyMovement")
    with_number = Registration.objects.filter(user__card_number__gt="")
    Movement.objects.filter(registration__in=with_number).update(
        member_number=Subquery(
            with_number.filter(pk=OuterRef("registration")).values("user__card_number")
        )
    )


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0017_language_of_a_guest"),
        ("members", "0026_export_permission"),
    ]

    operations = [
        migrations.AddField(
            model_name="moneymovement",
            name="member_number",
            field=models.CharField(
                blank=True, max_length=50, verbose_name="Membership card number"
            ),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
