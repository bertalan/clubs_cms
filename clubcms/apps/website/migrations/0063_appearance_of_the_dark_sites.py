"""
A site that is dark says so in the new choice. No site changes its look.

Until now the colour scheme alone decided it, and with a scheme it still does: here the
panel gets the value that agrees with it. Backwards there is nothing to do.
"""

from django.db import migrations


def keep_the_version(apps, schema_editor):
    SiteSettings = apps.get_model("website", "SiteSettings")
    SiteSettings.objects.filter(color_scheme__is_dark_mode=True).update(appearance="dark")


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0062_appearance"),
    ]

    operations = [
        migrations.RunPython(keep_the_version, migrations.RunPython.noop),
    ]
