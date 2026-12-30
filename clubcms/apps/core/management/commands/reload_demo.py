"""
Replace the whole site with new demo data, like the button in the admin.

    python manage.py reload_demo            # lists what it would delete and load
    python manage.py reload_demo --apply    # does it, only with DEMO_SITE=True

It makes a backup of the database first. If the load fails, the site stays as it was.
"""

import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.core.demo import reload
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
                "{photos} photos, {photos_missing} photos not downloaded. "
                "Copy of the database before the reload: {backup}".format(**status.data)
            )
        )

    def _show_plan(self):
        folder = Path(settings.PRIVATE_MEDIA_ROOT) / "backups"
        self.stdout.write(f"First it would save a copy of the database in {folder}.")
        with tempfile.TemporaryDirectory() as demo:
            language = reload.LANGUAGES[0]
            call_command("build_demo_db", lang=language, output_dir=demo, verbosity=0)
            DemoLoader(
                Path(demo) / f"demo_{language}.sqlite3", self.stdout, self.style
            ).load(primary=True, flush=True, dry_run=True)
        call_command("remove_card_files", stdout=self.stdout)
        if not settings.DEMO_SITE:
            self.stdout.write("--apply also needs DEMO_SITE=True, which is not set here.")
