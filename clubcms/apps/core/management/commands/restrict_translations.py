"""
Restrict the translations left public when their original page was restricted.

New restrictions reach the translations by themselves: this command is for the
ones set before that, and to check the site.

It never makes a page more public. A translation opened on purpose by staff is
listed too, and --apply restricts it again.

    python manage.py restrict_translations            # list only
    python manage.py restrict_translations --apply
"""

from django.core.management.base import BaseCommand
from wagtail.models import Page

from apps.core.translation_privacy import covers, originals, protect, unprotected


class Command(BaseCommand):
    help = "List, or fix with --apply, the translations more public than their original page."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Change the data. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        fixed = 0
        for restriction in originals():
            pages = protect(restriction) if apply else unprotected(restriction)
            fixed += len(pages)
            for page in pages:
                self._line("restricted" if apply else "to restrict", page, restriction)
        for restriction in originals():
            for page in self._more_public_originals(restriction):
                self._line("original more public, not changed", page, restriction)
        self.stdout.write(
            f"Translations {'restricted' if apply else 'to restrict'}: {fixed}, "
            "with the pages below them"
        )
        if fixed and not apply:
            self.stdout.write("Nothing changed: run again with --apply.")

    def _line(self, what, page, restriction):
        state = "" if page.live else ", draft"
        self.stdout.write(
            f"{what}: {page.url or page.url_path} ({page.locale.language_code}{state}), "
            f"{restriction.restriction_type} on "
            f"{restriction.page.url or restriction.page.url_path}"
        )

    def _more_public_originals(self, restriction):
        """Other versions of the page that staff restricted only in this language."""
        others = Page.objects.filter(translation_key=restriction.page.translation_key)
        waiting = {page.pk for page in unprotected(restriction)}
        return [
            page
            for page in others.exclude(pk=restriction.page_id).exclude(pk__in=waiting)
            if not any(covers(existing, restriction) for existing in page.get_view_restrictions())
        ]
