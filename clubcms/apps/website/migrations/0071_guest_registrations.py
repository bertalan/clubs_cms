"""
The box "Allow guest registration" of an event starts to count.

Nobody read the box until now: guests could register for every event. No value changes here,
so an event where the box is off is closed to guests as soon as the site is updated.

The operations change only help texts.
"""

import apps.core.secret_field
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0070_sale_conditions_page'),
    ]

    operations = [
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
