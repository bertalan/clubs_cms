"""
Hide the photos that older versions made public before approval.

Uploads used to create a Wagtail image, public under /media/ with its EXIF
data, before anybody approved them. This command

- moves the photos still waiting for approval to the private storage, without
  metadata, and deletes their Wagtail image;
- deletes the Wagtail image of rejected photos, keeping the record;
- counts the approved photos that carry a GPS position, without changing them.

An image that is used elsewhere is kept and reported. The check relies on the
reference index of Wagtail: run rebuild_references_index first. The index does
not know images used only in the unpublished changes of a page.

    python manage.py clean_photo_uploads            # list only
    python manage.py clean_photo_uploads --apply
"""

import os
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from wagtail.models import ReferenceIndex

from apps.core.images import clean_photo, has_gps
from apps.website.models.uploads import PhotoUpload


class Command(BaseCommand):
    help = "List, or fix with --apply, the photos public before their approval."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Change the data. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        if options["apply"]:
            self._refuse_root()
        public = PhotoUpload.objects.filter(is_approved=False, image__isnull=False)
        upload_ids = list(public.order_by("pk").values_list("pk", flat=True))
        for pk in upload_ids:
            with transaction.atomic():
                # Read again under a lock: staff may be moderating right now.
                upload = public.select_for_update().filter(pk=pk).first()
                if upload:
                    image_id = upload.image_id
                    result = self._clean(upload, options["apply"])
                    self.stdout.write(f"Upload {pk}, image {image_id}: {result}")

        if not upload_ids:
            self.stdout.write("Nothing to clean.")
        elif not options["apply"]:
            self.stdout.write("Nothing was changed. Run with --apply to do it.")
        self._count_gps()

    def _refuse_root(self):
        """Private files are readable by their owner only: root must not own them."""
        folder = Path(settings.PRIVATE_MEDIA_ROOT)
        # Where the application itself runs as root, as in Docker, root owns the folder.
        if os.geteuid() == 0 and folder.exists() and folder.stat().st_uid != 0:
            raise CommandError(
                f"Do not run this as root: {folder} belongs to another user, who could"
                " not read the new files. Run it as its owner. Nothing was changed."
            )

    def _clean(self, upload, apply):
        """Hide one photo, or only check it, and return the line to print."""
        image = upload.image
        uses = self._other_uses(upload)
        if uses:
            return f"kept, used by {', '.join(uses)}"

        photo = ""
        if upload.is_pending:
            try:
                with image.file.open("rb") as original:
                    photo = clean_photo(original)
            except (OSError, ValidationError):
                return "kept, the file cannot be read"

        if apply:
            # Unlink first: deleting the image would delete the upload too.
            upload.image = None
            upload.file = photo
            upload.save(update_fields=["image", "file"])
            image.delete()
        if photo:
            return "waiting for approval, move to the private storage"
        return "rejected, delete the image"

    def _other_uses(self, upload):
        """Where the image appears, apart from this upload."""
        references = (
            ReferenceIndex.get_references_to(upload.image)
            .exclude(
                base_content_type=ContentType.objects.get_for_model(PhotoUpload),
                object_id=str(upload.pk),
            )
            .select_related("content_type")
        )
        uses = {f"{ref.content_type.model} {ref.object_id}" for ref in references}
        # Uploads start in the Root collection: staff moved this one to an album.
        if upload.image.collection.depth > 1:
            uses.add(f"collection {upload.image.collection_id}")
        return sorted(uses)

    def _count_gps(self):
        with_gps = unreadable = 0
        approved = PhotoUpload.objects.filter(is_approved=True, image__isnull=False)
        for upload in approved.select_related("image").iterator():
            try:
                with upload.image.file.open("rb") as photo:
                    with_gps += has_gps(photo)
            except Exception:  # missing or damaged file
                unreadable += 1
        self.stdout.write(f"Approved photos with GPS data: {with_gps} (not changed)")
        if unreadable:
            self.stdout.write(f"Approved photos that cannot be read: {unreadable}")
