"""
The colours of the installed app can be empty: then they are the ones of the theme.

Until now every site was born with a dark blue and with white, whatever its theme. Those
two values go away wherever they are, also where a club typed exactly the same: the data
does not say who wrote them. Typed again after this migration, they stay. Every other
colour stays. Backwards the fields stay empty, and the pages use the theme.
"""

from django.db import migrations, models

FIRST_VALUES = {"pwa_theme_color": "#0F172A", "pwa_background_color": "#FFFFFF"}


def forget_the_first_values(apps, schema_editor):
    SiteSettings = apps.get_model("website", "SiteSettings")
    for field, value in FIRST_VALUES.items():
        SiteSettings.objects.filter(**{f"{field}__iexact": value}).update(**{field: ""})


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0067_whole_years'),
    ]

    operations = [
        migrations.AlterField(
            model_name='sitesettings',
            name='pwa_background_color',
            field=models.CharField(blank=True, default='', help_text='Colour of the splash screen while the installed app opens, as a hex code like #FFFFFF. Leave empty for the colour of the theme.', max_length=7, verbose_name='PWA background colour'),
        ),
        migrations.AlterField(
            model_name='sitesettings',
            name='pwa_theme_color',
            field=models.CharField(blank=True, default='', help_text='Colour of the browser bar on phones, as a hex code like #0F172A. Leave empty for the colour of the theme.', max_length=7, verbose_name='PWA theme colour'),
        ),
        migrations.RunPython(forget_the_first_values, migrations.RunPython.noop),
    ]
