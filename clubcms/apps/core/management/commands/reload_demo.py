"""
Replace the whole site with new demo data, like the button in the admin.

    python manage.py reload_demo            # lists what it would delete and load
    python manage.py reload_demo --apply    # does it, only with DEMO_SITE=True

It makes a backup of the database first, unless the site already reloads itself. If the
load fails, the site stays as it was. Only the button in the admin, which asks for the
name of the site, turns on the automatic reload.
"""

import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.core.demo import automatic, reload, wipe
from apps.core.demo.loader import DemoLoader


class Command(BaseCommand):
    help = "Replace the whole site with new demo data, after a backup of the database"

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Really do it. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        if not options["apply"]:
            self._show_plan()
            return
        if not settings.DEMO_SITE:
            raise CommandError(
                "This is not a demo site. Set DEMO_SITE=True in the environment "
                "only if all its content can be deleted."
            )
        try:
            state = reload.run_now(self.stdout, self.style)
        except reload.AlreadyRunning:
            raise CommandError("A reload is already waiting or running.")
        status = reload.last_reload()
        if state != reload.State.DONE:
            raise CommandError(str(status.problem.label))
        self.stdout.write(
            self.style.SUCCESS(
                "The site has new demo data: {pages} pages, {members} members, "
                "{photos} photos.".format(**status.data)
            )
        )
        if "backup" in status.data:
            self.stdout.write(
                f"Copy of the database before the reload: {status.data['backup']}"
            )

    def _show_plan(self):
        folder = Path(settings.PRIVATE_MEDIA_ROOT) / wipe.BACKUPS
        if automatic.is_armed():
            self.stdout.write(f"It would delete the copies of the database in {folder}.")
        else:
            self.stdout.write(f"First it would save a copy of the database in {folder}.")
        self.stdout.write(
            "\nThen it would delete the uploaded files, except the photos of the demo, "
            "and these rows:"
        )
        rows = {model._meta.label: count for model, count in wipe.rows_to_wipe().items()}
        for label in sorted(rows):
            self.stdout.write(f"  {rows[label]:>6}  {label}")
        with tempfile.TemporaryDirectory() as demo:
            language = reload.LANGUAGES[0]
            call_command("build_demo_db", lang=language, output_dir=demo, verbosity=0)
            DemoLoader(
                Path(demo) / f"demo_{language}.sqlite3", self.stdout, self.style
            ).show_content()
        if not settings.DEMO_SITE:
            self.stdout.write("--apply also needs DEMO_SITE=True, which is not set here.")
