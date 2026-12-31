"""
A site keeps the functions it already uses. On a new and empty database they stay off.

Online payments need nothing here: the switches of Stripe and PayPal were already there.
"""

import os

from django.db import migrations


def exchange_was_open():
    """Until this release the exchange was switched on by a variable of the server."""
    return os.environ.get("FEDERATION_ENABLED", "").lower() in ("true", "1", "yes")


def functions_in_use(apps):
    def has(app, model, **filters):
        return apps.get_model(app, model).objects.filter(**filters).exists()

    in_use = {
        "newsletter_enabled": has("website", "NewsletterSubscription")
        or has("website", "SentNewsletter"),
        "mutual_aid_enabled": has("mutual_aid", "AidRequest")
        or has("members", "ClubUser", aid_available=True),
        "federation_enabled": exchange_was_open() and has("federation", "FederatedClub"),
    }
    return {name: True for name, used in in_use.items() if used}


def keep_the_used_functions(apps, schema_editor):
    switches = functions_in_use(apps)
    if not switches:
        return
    SiteSettings = apps.get_model("website", "SiteSettings")
    for site in apps.get_model("wagtailcore", "Site").objects.all():
        SiteSettings.objects.update_or_create(site=site, defaults=switches)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0053_functions_start_off"),
        ("federation", "0013_encrypt_partner_secrets"),
        ("members", "0013_directory_help_text"),
        ("mutual_aid", "0003_alter_aidprivacysettings_show_bio_on_aid_and_more"),
    ]

    operations = [
        migrations.RunPython(keep_the_used_functions, migrations.RunPython.noop),
    ]
