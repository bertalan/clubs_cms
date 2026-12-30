"""
Copies the manifests from the folders to the table of the themes.

It runs after every ``migrate`` and with ``manage.py sync_themes --apply``. It never
deletes a row and never turns a theme on or off: when a folder comes back, the
theme is as it was.
"""

import logging

from django.db import connection, transaction

from . import registry
from .manifest import SLUG
from .models import Theme

logger = logging.getLogger(__name__)

FIELDS = ("manifest", "errors", "is_missing")


def changes() -> list[Theme]:
    """The rows to write, new or changed. Nothing is saved."""
    installed = registry.installed()
    if not installed.themes and not installed.broken:
        # A folder that is not mounted, more likely than a site without themes.
        logger.error("No theme in THEME_DIRS: the table of the themes stays as it is.")
        return []

    rows = {row.slug: row for row in Theme.objects.all()}
    wanted = {
        slug: {"manifest": theme.source, "errors": [], "is_missing": False}
        for slug, theme in installed.themes.items()
    }
    for path, errors in installed.broken.items():
        slug = path.parent.name
        if slug not in wanted and SLUG.fullmatch(slug):
            wanted[slug] = {"errors": errors, "is_missing": False}
    for slug in rows.keys() - wanted.keys():
        wanted[slug] = {"errors": [], "is_missing": True}

    changed = []
    for slug, values in sorted(wanted.items()):
        # The first time every theme is on. Later a new one waits for the staff.
        row = rows.get(slug) or Theme(slug=slug, is_enabled=not rows)
        if row.origin != Theme.Origin.FOLDER:
            continue
        if row.pk is None or any(getattr(row, k) != v for k, v in values.items()):
            for name, value in values.items():
                setattr(row, name, value)
            changed.append(row)
    return changed


def sync(**kwargs):
    """Write the changes. Connected to ``post_migrate``."""
    # ``migrate <app>`` on a new database can end before the table exists.
    if Theme._meta.db_table not in connection.introspection.table_names():
        return
    with transaction.atomic():
        changed = changes()
        # ignore_conflicts: another process may be doing the same.
        Theme.objects.bulk_create(
            [row for row in changed if row.pk is None], ignore_conflicts=True
        )
        # Not is_enabled, which the staff may be changing now.
        Theme.objects.bulk_update([row for row in changed if row.pk], FIELDS)
    for row in changed:
        if row.is_missing:
            logger.error("Theme %s: its folder is missing.", row.slug)
        for error in row.errors:
            logger.error("Theme %s: %s", row.slug, error)
