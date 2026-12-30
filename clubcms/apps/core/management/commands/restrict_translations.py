"""
Restrict the translations left public when their original page was restricted.

New restrictions reach the translations by themselves: this command is for the
ones set before that, and to check the site.

It never makes a page more public. A translation opened on purpose by staff is
listed too, and --apply restricts it again.

Somebody has to check by hand the other versions more public than a restricted
page: the original of a translation that staff restricted, and the copies made by
code, where nothing says which version is the original. The command never changes
them, because they can be public on purpose.

    python manage.py restrict_translations            # list only
    python manage.py restrict_translations --apply
"""

from django.core.management.base import BaseCommand
from wagtail.models import Page

from apps.core.translation_privacy import (
    covers,
    is_recorded,
    originals,
    protect,
    translation_steps,
    unprotected,
)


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
        by_hand = set()
        for restriction in originals():
            pages = self._more_public(restriction)
            steps = translation_steps([page.translation_key for page in pages])
            for page in pages:
                known = is_recorded(page.locale_id, steps[page.translation_key])
                what = (
                    "original more public, not changed"
                    if known
                    else "to check by hand, original not known"
                )
                self._line(what, page, restriction)
                by_hand.add(page.pk)
        if by_hand:
            self.stdout.write(f"Pages to check by hand: {len(by_hand)}")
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

    def _more_public(self, restriction):
        """
        Other versions of the restricted pages that --apply leaves more public.

        Parents first, without the pages below them.
        """
        restricted = Page.objects.descendant_of(restriction.page, inclusive=True)
        others = Page.objects.filter(translation_key__in=restricted.values("translation_key"))
        done = [restriction.page.path, *(page.path for page in unprotected(restriction))]
        found = []
        for page in others.order_by("path"):
            if page.path.startswith(tuple(done)):
                continue
            if not any(covers(existing, restriction) for existing in page.get_view_restrictions()):
                done.append(page.path)
                found.append(page)
        return found
