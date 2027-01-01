"""
The box "Allow guest registration" of an event starts to count. No event closes by itself.

Nobody read the box until now: guests register for every event. So every event that is online in
a language gets the box on, which is what it does today. Where staff had switched it off, the
last revision still says so: it shows as a change to publish, and it counts from then on.

Backwards there is nothing to do: the code before does not read the box. The other
operations change only help texts.
"""

import apps.core.secret_field
from django.db import migrations, models


def keep_the_events_open_to_guests(apps, schema_editor):
    EventDetailPage = apps.get_model("website", "EventDetailPage")
    # The box of the original counts, and it can be offline while a translation is online.
    online = EventDetailPage.objects.filter(live=True).values_list("translation_key", flat=True)
    closed = EventDetailPage.objects.filter(
        translation_key__in=list(online), allow_guests=False
    )
    with_the_choice = list(
        closed.filter(latest_revision__content__allow_guests=False).values_list("pk", flat=True)
    )
    EventDetailPage.objects.filter(pk__in=with_the_choice).update(has_unpublished_changes=True)
    closed.update(allow_guests=True)


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0070_sale_conditions_page'),
    ]

    operations = [
        migrations.RunPython(keep_the_events_open_to_guests, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='paymentsettings',
            name='bank_transfer_enabled',
            field=models.BooleanField(default=False, help_text='If on, people can pay event fees by bank transfer. They get the account details on screen and by email.', verbose_name='Bank transfer enabled'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='paypal_live_enabled',
            field=models.BooleanField(default=False, help_text="If on, people can pay event fees with PayPal. Ask the club's own adviser before switching it on.", verbose_name='PayPal enabled (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='paypal_test_enabled',
            field=models.BooleanField(default=False, help_text="If on, people can pay event fees with PayPal. Ask the club's own adviser before switching it on.", verbose_name='PayPal enabled (test)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_live_enabled',
            field=models.BooleanField(default=False, help_text="If on, people can pay event fees by card through Stripe. Ask the club's own adviser before switching it on.", verbose_name='Stripe enabled (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_live_webhook_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='With test mode off, open Developers > Webhooks and add the endpoint https://your-domain/en/events/payment/webhook/stripe/ with the event checkout.session.completed, then copy its signing secret (whsec_...). It confirms payments even when the person does not come back to the site after paying.', max_length=255, verbose_name='Stripe webhook secret (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_test_enabled',
            field=models.BooleanField(default=False, help_text="If on, people can pay event fees by card through Stripe. Ask the club's own adviser before switching it on.", verbose_name='Stripe enabled (test)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_test_webhook_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='In test mode, open Developers > Webhooks and add the endpoint https://your-domain/en/events/payment/webhook/stripe/ with the event checkout.session.completed, then copy its signing secret (whsec_...). It confirms payments even when the person does not come back to the site after paying.', max_length=255, verbose_name='Stripe webhook secret (test)'),
        ),
    ]
