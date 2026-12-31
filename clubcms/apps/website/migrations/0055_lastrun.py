"""
The last run of the jobs that delete personal data after a notice.

The 30 days to confirm a newsletter address start in 0051. The first run of the job can be
much later, so the days are counted from here.
"""

from django.db import migrations, models
from django.utils import timezone


def start_to_count(apps, schema_editor):
    apps.get_model("website", "LastRun").objects.create(
        job="newsletter-addresses", at=timezone.now()
    )


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0054_keep_the_used_functions"),
    ]

    operations = [
        migrations.CreateModel(
            name="LastRun",
            fields=[
                (
                    "job",
                    models.CharField(
                        max_length=50,
                        primary_key=True,
                        serialize=False,
                        verbose_name="Name",
                    ),
                ),
                ("at", models.DateTimeField(verbose_name="Date")),
            ],
            options={
                "verbose_name": "Last run",
                "verbose_name_plural": "Last runs",
            },
        ),
        migrations.RunPython(start_to_count, migrations.RunPython.noop),
    ]
