"""
Hide the photos that older versions made public before approval.

Uploads used to create a Wagtail image, public under /media/ with its EXIF
data, before anybody approved them. This command

- moves the photos still waiting for approval to the private storage, without
  metadata, and deletes their Wagtail image;
- deletes the Wagtail image of rejected photos, keeping the record;
- does the same as for waiting photos with the cover image of the contributions
  that nobody has published yet: publishing the page makes it public again;
- replaces the file of the approved photos, and of the cover images of published
  contributions, that carry a GPS position with a copy without metadata;
- does the same with the other images of the library that carry a GPS position:
  those of the staff, and photos of members who are gone, because their record was
  deleted with the member. Their position is not saved and nobody gets a notice.

The position of a waiting or approved photo is saved for its author only, who has
90 days to confirm it, and one notice tells each author. The next run asks again
the authors whose email failed or was skipped. Without a gallery page online, where the
authors answer, nobody gets a notice. The output never shows a position.

An image to delete that is used elsewhere is kept and reported. The check relies
on the reference index of Wagtail: run rebuild_references_index first. The index
does not know images used only in the unpublished changes of a page.

    python manage.py clean_photo_uploads            # list only
    python manage.py clean_photo_uploads --apply
"""

import os
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import CharField, Exists, F, OuterRef, Q
from django.db.models.functions import Cast
from wagtail.images import get_image_model
from wagtail.models import Revision

from apps.core.images import clean_photo, clean_public_image, has_gps
from apps.website.models import EventDetailPage, NewsPage
from apps.website.models.uploads import PhotoUpload, other_uses
from apps.website.services_photos import ask_author, authors_to_ask, gallery_online


class Command(BaseCommand):
    help = (
        "List, or fix with --apply, the photos public before their approval or "
        "with a GPS position in the public file."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Change the data. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        if apply:
            self._refuse_root()
        self.to_ask = set()  # authors of the positions found in this run
        self.covers = set()  # images of contributions, already dealt with
        self.unreadable = 0
        photos = PhotoUpload.objects.filter(is_approved=False, image__isnull=False)
        found = self._each(photos, "image", self._hide_photo, apply)

        # The admin signs every revision, the contributions form does not: a page
        # whose owner signed one was written by the staff.
        signed_by_owner = Revision.page_revisions.filter(
            object_id=Cast(OuterRef("pk"), CharField()), user=OuterRef("owner")
        )
        never_published = Q(live=False, first_published_at=None)
        contributions = [
            model.objects.filter(
                ~Exists(signed_by_owner),
                cover_image__uploaded_by_user=F("owner"),
                cover_upload=None,
            )
            for model in (NewsPage, EventDetailPage)
        ]
        for pages in contributions:
            waiting = pages.filter(never_published)
            found += self._each(waiting, "cover_image", self._hide_cover, apply)

        approved = PhotoUpload.objects.filter(is_approved=True, image__isnull=False)
        published = self._move_positions(approved, "image", apply)
        for pages in contributions:
            pages = pages.exclude(never_published)
            published += self._move_positions(pages, "cover_image", apply)
        self.stdout.write(f"Published photos with a position in the file: {published}")
        found += published

        found += self._clean_other_images(apply)
        if self.unreadable:
            self.stdout.write(f"Published photos that cannot be read: {self.unreadable}")

        # Last, and from the database: a run that stops earlier tells nobody, and
        # the next one tells everybody.
        authors = list(authors_to_ask(self.to_ask))
        if authors and not gallery_online():
            self.stdout.write(
                f"Authors who get no notice: {len(authors)}. There is no gallery page online, "
                "where they would answer. The positions stay private and are deleted after "
                "the 90 days. Run again with --apply if the page goes online before."
            )
            authors = []
        self.stdout.write(f"Authors to ask: {len(authors)}")
        if apply:
            self._ask(authors)

        if not found and not authors:
            self.stdout.write("Nothing to clean.")
        elif not apply:
            self.stdout.write("Nothing was changed. Run with --apply to do it.")

    def _ask(self, authors):
        results = Counter(ask_author(author) for author in authors)
        self.stdout.write(
            "Emails: "
            + ", ".join(f"{results[name]} {name}" for name in ("sent", "failed", "skipped"))
        )
        if results[None]:
            self.stdout.write(
                f"Authors with emails turned off, told only on the site: {results[None]}"
            )
        if results["failed"] or results["skipped"]:
            self.stdout.write(
                "The reasons are in the notifications of the admin. "
                "Run again with --apply to ask these authors again."
            )

    def _refuse_root(self):
        """Private files are readable by their owner only: root must not own them."""
        folder = Path(settings.PRIVATE_MEDIA_ROOT)
        # Where the application itself runs as root, as in Docker, root owns the folder.
        if os.geteuid() == 0 and folder.exists() and folder.stat().st_uid != 0:
            raise CommandError(
                f"Do not run this as root: {folder} belongs to another user, who could"
                " not read the new files. Run it as its owner. Nothing was changed."
            )

    def _each(self, queryset, field, hide, apply):
        """Hide the image in ``field`` of every row; return how many rows."""
        ids = list(queryset.order_by("pk").values_list("pk", flat=True))
        for pk in ids:
            with transaction.atomic():
                # Read again under a lock: staff may be moderating right now.
                row = queryset.select_for_update(of=("self",)).filter(pk=pk).first()
                if row is None:
                    continue
                image = getattr(row, field)
                name = "Upload" if isinstance(row, PhotoUpload) else "Page"
                line = f"{name} {pk}, image {image.pk}: "
                uses = set(other_uses(image, row))
                if field == "cover_image":
                    uses |= self._pages_with_cover(row, image)
                if uses:
                    line += f"kept, used by {', '.join(sorted(uses))}"
                else:
                    try:
                        line += hide(row, image, apply)
                    except (OSError, ValidationError):
                        line += "kept, the file cannot be read"
                self.stdout.write(line)
        return len(ids)

    def _pages_with_cover(self, page, image):
        """
        The other pages, as a draft translation, that would lose this cover.

        From the table and not from the reference index, which can be old.
        """
        others = type(page).objects.filter(cover_image=image).exclude(pk=page.pk)
        return {f"{page._meta.model_name} {pk}" for pk in others.values_list("pk", flat=True)}

    def _hide_photo(self, upload, image, apply):
        photo = ""
        if upload.is_pending:
            photo = self._clean_copy(image)
            self._take_position(upload, image)
            self._note(upload)
        if apply:
            # Unlink first: deleting the image would delete the upload too.
            upload.image = None
            upload.file = photo
            upload.save(update_fields=["image", "file", *upload.POSITION_FIELDS])
            image.delete()
        if photo:
            return "waiting for approval, move to the private storage"
        return "rejected, delete the image"

    def _hide_cover(self, page, image, apply):
        upload = PhotoUpload(
            title=image.title,
            file=self._clean_copy(image),
            uploaded_by=page.owner,
            page=page,
        )
        self._take_position(upload, image)
        self._note(upload)
        self.covers.add(image.pk)
        if apply:
            upload.save()
            image.delete()  # also empties the field of the page
        return "cover waiting for approval, move to the private storage"

    def _clean_copy(self, image):
        with image.file.open("rb") as original:
            return clean_photo(original)

    def _take_position(self, upload, image):
        """Copy the position from the file to ``upload``, to be saved by the caller."""
        with image.file.open("rb") as original:
            upload.ask_about_position(original)

    def _note(self, upload):
        if upload.position_confirm_by:
            self.to_ask.add(upload.uploaded_by_id)

    def _has_position(self, image):
        try:
            with image.file.open("rb") as photo:
                return has_gps(photo)
        except Exception:  # missing, or damaged in many different ways
            self.unreadable += 1
            return False

    def _move_positions(self, queryset, field, apply):
        """Take the position out of the published photos; return how many had one."""
        found = 0
        for pk in list(queryset.order_by("pk").values_list("pk", flat=True)):
            # One transaction for the position and the new file: the old file is
            # deleted only after both are saved.
            with transaction.atomic():
                row = queryset.select_for_update(of=("self",)).filter(pk=pk).first()
                if row is None:
                    continue
                image = getattr(row, field)
                if isinstance(row, PhotoUpload):
                    name, upload = "Upload", row
                elif image.pk in self.covers:  # shared with a translation
                    continue
                else:
                    name, upload = "Page", self._cover_record(row, image)
                    self.covers.add(image.pk)
                if not self._has_position(image):
                    continue
                found += 1
                line = f"{name} {pk}, image {image.pk}: "
                try:
                    self._take_position(upload, image)
                    if apply:
                        clean_public_image(image)
                        if upload.position_confirm_by:
                            upload.save()
                    else:
                        self._clean_copy(image)
                    self._note(upload)
                    line += "published with a position in the file, clean the file"
                except (OSError, ValidationError):
                    line += "kept, the file with a position cannot be cleaned"
                self.stdout.write(line)
        return found

    def _cover_record(self, page, image):
        """The record that shows a published cover, and its place, to its author."""
        return PhotoUpload(
            title=image.title,
            image=image,
            uploaded_by=page.owner,
            page=page,
            is_approved=True,
            approved_at=page.first_published_at,
        )

    def _clean_other_images(self, apply):
        """
        Clean the images without the record of an upload; return how many had a position.

        Without their titles in the output, because a title can hold a name.
        """
        others = get_image_model().objects.filter(photo_uploads=None)
        ids = others.exclude(pk__in=self.covers).order_by("pk")
        found = 0
        for pk in list(ids.values_list("pk", flat=True)):
            with transaction.atomic():
                image = others.select_for_update(of=("self",)).filter(pk=pk).first()
                if image is None or not self._has_position(image):
                    continue
                found += 1
                line = f"Image {pk}: position in the public file, "
                try:
                    if apply:
                        clean_public_image(image)
                    else:
                        self._clean_copy(image)
                    line += "clean the file"
                except (OSError, ValidationError):
                    line += "cannot be cleaned, replace it by hand"
                self.stdout.write(line)
        self.stdout.write(f"Other public images with a position in the file: {found}")
        return found
