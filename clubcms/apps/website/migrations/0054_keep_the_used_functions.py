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
        # A page that is live answered the visitors, also when nobody had written yet.
        "newsletter_enabled": has("website", "NewsletterSubscription")
        or has("website", "SentNewsletter")
        or has("website", "NewsletterPage", live=True),
        "mutual_aid_enabled": has("mutual_aid", "AidRequest")
        or has("members", "ClubUser", aid_available=True)
        or has("mutual_aid", "MutualAidPage", live=True),
        # Not for the page alone: the switch opens also the API, which was closed.
        "federation_enabled": exchange_was_open() and has("federation", "FederatedClub"),
    }
    return {name: True for name, used in in_use.items() if used}


def say_which_pages_are_hidden(apps):
    for page in apps.get_model("federation", "FederationInfoPage").objects.filter(live=True):
        print(
            f'\n    The page "{page.title}" is now hidden. To show it, switch on "Exchange '
            'with other clubs" in Settings > Site settings > Functions.'
        )


def keep_the_used_functions(apps, schema_editor):
    switches = functions_in_use(apps)
    if "federation_enabled" not in switches:
        say_which_pages_are_hidden(apps)
    if not switches:
        return
    SiteSettings = apps.get_model("website", "SiteSettings")
    for site in apps.get_model("wagtailcore", "Site").objects.all():
        SiteSettings.objects.update_or_create(site=site, defaults=switches)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0053_functions_start_off"),
        ("federation", "0014_aid_areas"),
        ("members", "0016_delete_former_members"),
        ("mutual_aid", "0005_emails_of_a_request"),
    ]

    operations = [
        migrations.RunPython(keep_the_used_functions, migrations.RunPython.noop),
    ]
