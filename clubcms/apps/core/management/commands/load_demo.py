"""
Management command to load ClubCMS demo content from a SQLite fixture.

Each language has its own .sqlite3 file with all data needed for a
complete standalone site.  Load one language as primary, then
optionally add more.

Usage:
    # What it would delete and load. Nothing changes without --apply:
    python manage.py load_demo --lang en --primary --flush

    # Fresh English site:
    python manage.py load_demo --lang en --primary --flush --apply

    # Add Italian pages to existing site:
    python manage.py load_demo --lang it --apply

    # Fresh Italian-primary site, then add English:
    python manage.py load_demo --lang it --primary --flush --apply
    python manage.py load_demo --lang en --apply
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.demo.loader import DemoLoader


class Command(BaseCommand):
    help = "Load demo content from a per-language SQLite fixture"

    def add_arguments(self, parser):
        parser.add_argument(
            "--lang",
            required=True,
            choices=["en", "it"],
            help="Language code of the fixture to load.",
        )
        parser.add_argument(
            "--primary",
            action="store_true",
            help=(
                "Set this language as the site's primary language "
                "(creates Site, sets root page)."
            ),
        )
        parser.add_argument(
            "--flush",
            action="store_true",
            help=(
                "Delete the content of the site before loading: all pages, settings, "
                "registrations, partner clubs and more, not only the demo."
            ),
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Really do it. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        lang = options["lang"]
        db_path = (
            Path(settings.BASE_DIR) / "fixtures" / "demo" / f"demo_{lang}.sqlite3"
        )

        loader = DemoLoader(db_path, self.stdout, self.style)
        loader.load(
            primary=options["primary"],
            flush=options["flush"],
            dry_run=not options["apply"],
        )
