"""
Copy the manifests of the themes from their folders to the database.

    python manage.py sync_themes           # only shows what would change
    python manage.py sync_themes --apply

``migrate`` does the same. This command is for a theme that was added, changed or
removed without a new version of the software. It ends with an error when a site
uses a theme that cannot be used, and names the site.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.core.theming import sync
from apps.core.theming.models import Theme
from apps.website.models import SiteSettings


class Command(BaseCommand):
    help = "Copy the manifests of the themes to the database. A dry run without --apply."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the changes.")

    def handle(self, *args, apply, **options):
        changed = sync.changes()
        for row in changed:
            self.stdout.write(f"{row.slug}: {self._what(row)}")
            for error in row.errors:
                self.stdout.write(f"  error: {error}")
        if apply:
            sync.sync()
        if not changed:
            self.stdout.write("Nothing to change.")
        elif not apply:
            self.stdout.write("Nothing was written. Add --apply to do it.")

        rows = {row.slug: row for row in [*Theme.objects.all(), *changed]}
        lost = [
            f"{settings.site}: {settings.theme}"
            for settings in SiteSettings.objects.select_related("site")
            if settings.theme not in rows or not rows[settings.theme].is_usable
        ]
        if lost:
            raise CommandError(
                "These sites show the fallback theme in place of their own: "
                + ", ".join(lost)
            )

    def _what(self, row):
        if row.is_missing:
            return "folder missing"
        if row.pk:
            return "changed"
        return "new, on" if row.is_enabled else "new, off"
