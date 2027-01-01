from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0012_accepted_conditions"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="eventregistration",
            options={
                "ordering": ["-registered_at"],
                "permissions": [
                    ("export_eventregistration", "Can export the people registered for an event"),
                    ("export_payments", "Can export the payments for the accountant"),
                ],
                "verbose_name": "Event Registration",
                "verbose_name_plural": "Event Registrations",
            },
        ),
        migrations.AddField(
            model_name="eventregistration",
            name="paid_on",
            field=models.DateField(
                blank=True,
                help_text=(
                    "The day when the money arrived. The site writes the present day if you set "
                    "the payment to paid and leave this empty. For a bank transfer, write the day "
                    "of the bank."
                ),
                null=True,
                verbose_name="Paid on",
            ),
        ),
        migrations.AddField(
            model_name="eventregistration",
            name="refunded_on",
            field=models.DateField(
                blank=True,
                help_text=(
                    "The day when the club gave the money back. The site writes the present day "
                    "if you set the payment to refunded and leave this empty."
                ),
                null=True,
                verbose_name="Refunded on",
            ),
        ),
        migrations.AddField(
            model_name="latepayment",
            name="paid_on",
            field=models.DateField(editable=False, null=True, verbose_name="Paid on"),
        ),
    ]
