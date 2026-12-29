"""
Hide the photos that older versions made public before approval.

Uploads used to create a Wagtail image, public under /media/ with its EXIF
data, before anybody approved them. This command

- moves the photos still waiting for approval to the private storage, without
  metadata, and deletes their Wagtail image;
- deletes the Wagtail image of rejected photos, keeping the record;
- does the same as for waiting photos with the cover image of the contributions
  that nobody has published yet: publishing the page makes it public again;
- replaces the file of the approved photos that carry a GPS position with a copy
  without metadata.

The position of a waiting or approved photo is saved for its author only, who has
90 days to confirm it, and one notice tells each author. The output never shows
a position.

An image to delete that is used elsewhere is kept and reported. The check relies
on the reference index of Wagtail: run rebuild_references_index first. The index
does not know images used only in the unpublished changes of a page.

    python manage.py clean_photo_uploads            # list only
    python manage.py clean_photo_uploads --apply
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import CharField, Exists, F, OuterRef
from django.db.models.functions import Cast
from wagtail.models import Page, ReferenceIndex, Revision

from apps.core.images import clean_photo, clean_public_image, has_gps
from apps.website.models import EventDetailPage, NewsPage
from apps.website.models.uploads import PhotoUpload
from apps.website.services_photos import ask_author, authors_to_ask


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
        self.to_confirm = []  # uploads with a position found in this run
        photos = PhotoUpload.objects.filter(is_approved=False, image__isnull=False)
        found = self._each(photos, "image", self._hide_photo, apply)

        # The admin signs every revision, the contributions form does not: a page
        # whose owner signed one was written by the staff.
        signed_by_owner = Revision.page_revisions.filter(
            object_id=Cast(OuterRef("pk"), CharField()), user=OuterRef("owner")
        )
        for model in (NewsPage, EventDetailPage):
            contributions = model.objects.filter(
                ~Exists(signed_by_owner),
                live=False,
                first_published_at=None,
                cover_image__uploaded_by_user=F("owner"),
                cover_upload=None,
            )
            found += self._each(contributions, "cover_image", self._hide_cover, apply)
        found += self._move_positions(apply)

        # Last, and from the database: a run that stops earlier tells nobody, and
        # the next one tells everybody.
        authors = list(authors_to_ask(self.to_confirm))
        self.stdout.write(f"Authors to ask: {len(authors)}")
        if apply:
            for author in authors:
                ask_author(author)

        if not found:
            self.stdout.write("Nothing to clean.")
        elif not apply:
            self.stdout.write("Nothing was changed. Run with --apply to do it.")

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
                uses = self._other_uses(image, row)
                if uses:
                    line += f"kept, used by {', '.join(uses)}"
                else:
                    try:
                        line += hide(row, image, apply)
                    except (OSError, ValidationError):
                        line += "kept, the file cannot be read"
                self.stdout.write(line)
        return len(ids)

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
        photo = self._clean_copy(image)
        if apply:
            PhotoUpload.objects.create(
                title=image.title, file=photo, uploaded_by=page.owner, page=page
            )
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
            self.to_confirm.append(upload.pk)

    def _move_positions(self, apply):
        """Take the position out of the published photos; return how many had one."""
        found = unreadable = 0
        approved = PhotoUpload.objects.filter(is_approved=True, image__isnull=False)
        for pk in list(approved.order_by("pk").values_list("pk", flat=True)):
            # One transaction for the position and the new file: the old file is
            # deleted only after both are saved.
            with transaction.atomic():
                upload = approved.select_for_update(of=("self",)).filter(pk=pk).first()
                if upload is None:
                    continue
                image = upload.image
                try:
                    with image.file.open("rb") as photo:
                        if not has_gps(photo):
                            continue
                except Exception:  # missing, or damaged in many different ways
                    unreadable += 1
                    continue
                found += 1
                line = f"Upload {pk}, image {image.pk}: "
                try:
                    self._take_position(upload, image)
                    if apply:
                        clean_public_image(image)
                        upload.save(update_fields=upload.POSITION_FIELDS)
                    else:
                        self._clean_copy(image)
                    self._note(upload)
                    line += "published with a position in the file, clean the file"
                except (OSError, ValidationError):
                    line += "kept, the file with a position cannot be cleaned"
                self.stdout.write(line)
        self.stdout.write(f"Published photos with a position in the file: {found}")
        if unreadable:
            self.stdout.write(f"Published photos that cannot be read: {unreadable}")
        return found

    def _other_uses(self, image, row):
        """Where the image appears, apart from the upload or page it came with."""
        model = PhotoUpload if isinstance(row, PhotoUpload) else Page
        references = (
            ReferenceIndex.get_references_to(image)
            .exclude(
                base_content_type=ContentType.objects.get_for_model(model),
                object_id=str(row.pk),
            )
            .select_related("content_type")
        )
        uses = {f"{ref.content_type.model} {ref.object_id}" for ref in references}
        # Uploads start in the Root collection: staff moved this one to an album.
        if image.collection.depth > 1:
            uses.add(f"collection {image.collection_id}")
        return sorted(uses)
