"""
The default accent colour reaches the contrast of 4.5:1 on white: it was 4.23.

A saved scheme changes only where it still has the old default. Backwards the
schemes keep the new colour: nothing says which ones had the old one.
"""

from django.db import migrations, models


def replace_the_old_default(apps, schema_editor):
    ColorScheme = apps.get_model("website", "ColorScheme")
    ColorScheme.objects.filter(accent__iexact="#8B5CF6").update(accent="#8453ED")


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0056_deletion_texts"),
    ]

    operations = [
        migrations.AlterField(
            model_name="colorscheme",
            name="accent",
            field=models.CharField(default="#8453ED", max_length=7, verbose_name="Accent colour"),
        ),
        migrations.RunPython(replace_the_old_default, migrations.RunPython.noop),
    ]
