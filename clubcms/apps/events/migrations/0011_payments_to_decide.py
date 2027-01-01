from django.db import migrations, models


def give_each_a_session(apps, schema_editor):
    """
    Going back, the session of every row must be different again.

    Bank transfers have none, so those that a person cancelled would all be the same.
    """
    LatePayment = apps.get_model("events", "LatePayment")
    for payment in LatePayment.objects.filter(reason="cancelled"):
        payment.session_id = f"cancelled-{payment.pk}"
        payment.save(update_fields=["session_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0010_notes_help_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="eventregistration",
            name="paid_amount",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                editable=False,
                max_digits=8,
                null=True,
                verbose_name="Amount paid",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="latepayment",
            name="one_late_payment_per_session",
        ),
        migrations.AlterField(
            model_name="latepayment",
            name="reason",
            field=models.CharField(
                choices=[
                    ("no_place", "The registration is cancelled or on the waiting list."),
                    ("paid", "The registration was already paid."),
                    ("offline", "The event is no longer online."),
                    ("unknown", "The registration no longer exists."),
                    ("cancelled", "The person paid and then cancelled the registration."),
                    ("unverified", "PayPal has not said if the payment has arrived."),
                    ("too_little", "The person paid less than the price."),
                ],
                max_length=20,
                verbose_name="Reason",
            ),
        ),
        migrations.AlterField(
            model_name="latepayment",
            name="decision",
            field=models.CharField(
                blank=True,
                choices=[
                    ("refunded", "Refunded"),
                    ("kept", "No refund"),
                    ("not_arrived", "It has not arrived"),
                ],
                max_length=20,
                verbose_name="Decision",
            ),
        ),
        migrations.AddConstraint(
            model_name="latepayment",
            constraint=models.UniqueConstraint(
                condition=models.Q(("reason", "cancelled"), _negated=True),
                fields=("provider", "session_id"),
                name="one_late_payment_per_session",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, give_each_a_session),
    ]
