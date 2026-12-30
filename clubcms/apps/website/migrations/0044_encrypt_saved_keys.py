"""The keys of the payment services, of the CAPTCHA and of the maps, encrypted."""

import apps.core.secret_field
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0043_theme_from_the_table'),
    ]

    operations = [
        migrations.AlterField(
            model_name='paymentsettings',
            name='paypal_live_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='Shown next to the Client ID of the same Live app in PayPal Developer > Apps & Credentials. Never share it.', max_length=255, verbose_name='PayPal secret (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='paypal_test_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='Shown next to the Client ID of the same Sandbox app in PayPal Developer > Apps & Credentials. Never share it.', max_length=255, verbose_name='PayPal secret (test)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_live_secret_key',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='In the Stripe Dashboard, turn off test mode and open Developers > API keys. Copy the secret key (sk_live_...) and never share it.', max_length=255, verbose_name='Stripe secret key (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_live_webhook_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='With test mode off, open Developers > Webhooks and add the endpoint https://your-domain/en/events/payment/webhook/stripe/ with the event checkout.session.completed, then copy its signing secret (whsec_...). It confirms payments even when the member does not come back to the site after paying.', max_length=255, verbose_name='Stripe webhook secret (live)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_test_secret_key',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='In the Stripe Dashboard, turn on test mode and open Developers > API keys. Copy the secret key (sk_test_...) and never share it.', max_length=255, verbose_name='Stripe secret key (test)'),
        ),
        migrations.AlterField(
            model_name='paymentsettings',
            name='stripe_test_webhook_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.payments', help_text='In test mode, open Developers > Webhooks and add the endpoint https://your-domain/en/events/payment/webhook/stripe/ with the event checkout.session.completed, then copy its signing secret (whsec_...). It confirms payments even when the member does not come back to the site after paying.', max_length=255, verbose_name='Stripe webhook secret (test)'),
        ),
        migrations.AlterField(
            model_name='sitesettings',
            name='captcha_secret_key',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.captcha', help_text='Found in the same Turnstile or hCaptcha dashboard as the site key. Never share it.', max_length=255, verbose_name='CAPTCHA secret key'),
        ),
        migrations.AlterField(
            model_name='sitesettings',
            name='map_api_key',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.website.map', max_length=255, verbose_name='Map API key'),
        ),
        apps.core.secret_field.encrypt_saved_secrets("website", "PaymentSettings"),
        apps.core.secret_field.encrypt_saved_secrets("website", "SiteSettings"),
    ]
