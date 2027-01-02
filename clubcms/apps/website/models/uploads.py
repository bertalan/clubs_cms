"""
Gallery upload models for member photo contributions.

PhotoUpload: tracks member-uploaded photos through a moderation workflow.
PhotoAlbum: the album of the gallery that receives the approved photos of an event.
"""

from datetime import timedelta
from functools import partial
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext, override
from django.utils.translation import gettext_lazy as _
from wagtail.images import get_image_model
from wagtail.models import Collection, Page, ReferenceIndex

from apps.core.images import clean_public_image, photo_preview, read_position
from apps.core.storage import PrivateMediaStorage

# How long the author of an older photo can decide about its position.
POSITION_CONFIRM_DAYS = 90


def is_photo_moderator(user) -> bool:
    """Who approves the photos of the members. The pages and the notices use this rule."""
    return user.is_active and (user.is_staff or user.is_superuser)


def photo_moderators():
    """The people of ``is_photo_moderator``."""
    return get_user_model().objects.filter(
        Q(is_staff=True) | Q(is_superuser=True), is_active=True
    )


def other_uses(image, row=None):
    """
    Where a public image appears, apart from the upload, page or member it belongs to.

    From the reference index of Wagtail, which does not know images used only in
    the unpublished changes of a page.
    """
    references = ReferenceIndex.get_references_to(image).select_related("content_type")
    if row:
        model = Page if isinstance(row, Page) else type(row)
        references = references.exclude(
            base_content_type=ContentType.objects.get_for_model(model),
            object_id=str(row.pk),
        )
    uses = {f"{ref.content_type.model} {ref.object_id}" for ref in references}
    # Uploads start in the Root collection: staff moved this one to an album.
    if image.collection.depth > 1:
        uses.add(f"collection {image.collection_id}")
    return sorted(uses)


class PhotoAlbum(models.Model):
    """
    The collection of the gallery with the approved photos of an event.

    Not a field of the event: the translations of an event share the album, and a
    page published from an older draft would lose it. The row without an event is
    for the other photos.
    """

    event_key = models.UUIDField(
        null=True,
        unique=True,
        editable=False,
        verbose_name=_("Event"),
        help_text=_("The translation key of the event page."),
    )
    collection = models.OneToOneField(
        Collection,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=_("Album"),
    )

    class Meta:
        verbose_name = _("photo album")
        verbose_name_plural = _("photo albums")

    def __str__(self) -> str:
        return self.collection.name

    @classmethod
    def for_event(cls, event):
        """
        Return the collection for a photo of ``event``, or of no event.

        Made the first time. None if the gallery has no root collection. Call it in
        a transaction: two approvals at the same time must not make two albums.
        """
        from apps.website.models.pages import EventDetailPage, GalleryPage

        gallery = (
            GalleryPage.objects.live()
            .exclude(root_collection=None)
            .select_related("locale")
            .order_by("pk")
            .first()
        )
        if gallery is None:
            return None
        root = Collection.objects.select_for_update().get(pk=gallery.root_collection_id)

        # The name of an album is public, so only a public page can give it: if there
        # is one, the translation in the language of the gallery.
        if event:
            pages = EventDetailPage.objects.live().public()
            pages = pages.filter(translation_key=event.translation_key)
            event = pages.filter(locale=gallery.locale).first() or pages.first()
        key = event.translation_key if event else None
        link = cls.objects.filter(event_key=key).select_related("collection").first()
        if link and link.collection.is_child_of(root):
            return link.collection

        if event:
            name = event.title
        else:
            with override(gallery.locale.language_code):
                name = gettext("Member photos")
        others = cls.objects.exclude(event_key=key).values("collection")
        same_name = root.get_children().filter(name=name)
        album = same_name.exclude(pk__in=others).first()
        if album is None:
            if event and same_name:
                with override(gallery.locale.language_code):
                    day = date_format(timezone.localtime(event.start_date))
                name = f"{name[:225]} ({day})"
            album = root.add_child(instance=Collection(name=name))
        cls.objects.update_or_create(event_key=key, defaults={"collection": album})
        return album


class PhotoUploadQuerySet(models.QuerySet):
    def pending(self):
        """Photos nobody has approved or rejected yet."""
        return self.filter(is_approved=False, rejection_reason="")


class PhotoUpload(models.Model):
    """
    Member-uploaded gallery photo that goes through a moderation workflow.

    Members with can_upload privilege may submit photos, optionally
    linked to an event.  Staff approve or reject uploads before they
    appear publicly.

    A pending photo is only in ``file``, without a public URL. Approval creates
    ``image`` from it; approval and rejection both delete the private file.

    With ``page`` it is the cover image of a contribution: publishing that page
    approves it (see ``signals.approve_pending_cover``).
    """

    title = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Title"),
    )
    file = models.FileField(
        storage=PrivateMediaStorage(),
        upload_to="photo_uploads",
        blank=True,
        verbose_name=_("File"),
    )
    preview = models.FileField(
        storage=PrivateMediaStorage(),
        upload_to="photo_previews",
        blank=True,
        editable=False,
        verbose_name=_("Preview"),
    )
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="photo_uploads",
        verbose_name=_("Image"),
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="photo_uploads",
        verbose_name=_("Uploaded by"),
    )
    event = models.ForeignKey(
        "website.EventDetailPage",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="photo_uploads",
        verbose_name=_("Event"),
    )
    page = models.OneToOneField(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="cover_upload",
        verbose_name=_("Page"),
    )
    tags = models.ManyToManyField(
        "website.PhotoTag",
        blank=True,
        related_name="photo_uploads",
        verbose_name=_("Tags"),
    )

    # Only if the author asked to keep it, or until ``position_confirm_by`` if the
    # author still has to answer. Read it with ``position_for``.
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name=_("Latitude"),
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name=_("Longitude"),
    )
    position_confirm_by = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Confirm the place by"),
    )
    POSITION_FIELDS = ("latitude", "longitude", "position_confirm_by")

    # --- Moderation fields ---
    is_approved = models.BooleanField(
        default=False,
        verbose_name=_("Approved"),
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_photos",
        verbose_name=_("Approved by"),
    )
    approved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Approved at"),
    )
    rejection_reason = models.TextField(
        blank=True,
        verbose_name=_("Rejection reason"),
        help_text=_(
            "Shown to the member on their uploads page. A photo that is not "
            "approved and has a reason counts as rejected."
        ),
    )

    # --- Timestamps ---
    uploaded_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Uploaded at"),
    )

    objects = PhotoUploadQuerySet.as_manager()

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = _("photo upload")
        verbose_name_plural = _("photo uploads")
        indexes = [
            models.Index(fields=["uploaded_by", "-uploaded_at"]),
            models.Index(fields=["is_approved", "-uploaded_at"]),
        ]

    def __str__(self) -> str:
        status = _("approved") if self.is_approved else _("pending")
        return f"{self._meta.verbose_name} {self.pk}: {self.uploaded_by} ({status})"

    @property
    def is_rejected(self) -> bool:
        """Return True if the photo has been rejected."""
        return not self.is_approved and bool(self.rejection_reason)

    @property
    def is_pending(self) -> bool:
        """Return True if the photo is awaiting moderation."""
        return not self.is_approved and not self.rejection_reason

    @property
    def source_file(self):
        """The photo that waits: private, or public for the older uploads."""
        return self.file or (self.image and self.image.file)

    def position_for(self, viewer) -> str:
        """
        Where the photo was taken, or "" if there is no position to show.

        For the author and the photo moderators only, and only for the author
        until the answer. Never print the fields in a template: this method is
        the check.
        """
        if self.latitude is None or self.longitude is None:
            return ""
        # In case the daily job did not run.
        if self.position_confirm_by and self.position_confirm_by < timezone.localdate():
            return ""
        if viewer.pk != self.uploaded_by_id and (
            self.position_confirm_by or not is_photo_moderator(viewer)
        ):
            return ""
        return f"{self.latitude:.5f}, {self.longitude:.5f}"

    def ask_about_position(self, photo):
        """
        Take the position from the file of an older upload, to be saved by the caller.

        Its author could not choose at the time, and now has to confirm it.
        """
        position = read_position(photo)
        if position and self.latitude is None:
            self.latitude, self.longitude = position
            self.position_confirm_by = timezone.localdate() + timedelta(
                days=POSITION_CONFIRM_DAYS
            )

    def discard_position(self):
        """Empty the position, to be saved by the caller."""
        self.latitude = self.longitude = self.position_confirm_by = None

    def can_be_moderated_by(self, user) -> bool:
        """The moderators, and for a cover image also who may edit its page."""
        return is_photo_moderator(user) or bool(
            self.page and self.page.permissions_for_user(user).can_edit()
        )

    def _collection(self):
        album = None if self.page_id else PhotoAlbum.for_event(self.event)
        return album or Collection.get_first_root_node()

    def approve(self, user):
        """
        Make the photo public in ``image``, clean, and delete the private file.

        A photo goes into the album of its event. A cover image does not.

        Call it in a transaction, with the row locked. ``user`` is None when a
        scheduled page goes live. Raises ValidationError, and changes nothing, if
        the file cannot be used.
        """
        try:
            # Uploads from before the private storage already have an image, as
            # the member sent it.
            if self.image_id:
                with self.image.file.open("rb") as original:
                    self.ask_about_position(original)
                if self.image.collection.depth == 1:  # or the staff moved it
                    self.image.collection = self._collection()
                clean_public_image(self.image)
            else:
                with self.file.open("rb") as photo:
                    self.image = get_image_model().objects.create(
                        title=self.title,
                        file=File(photo, name=Path(self.file.name).name),
                        uploaded_by_user=self.uploaded_by,
                        collection=self._collection(),
                    )
        except (OSError, ValidationError) as error:
            raise ValidationError(
                _(
                    "The photo '%(title)s' was not approved: its file is missing, "
                    "damaged or too large. Reject it and ask the member to send it "
                    "again."
                ),
                params={"title": self.title},
            ) from error
        self.discard_files()
        self.is_approved = True
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(
            update_fields=[
                "image",
                "file",
                "preview",
                *self.POSITION_FIELDS,
                "is_approved",
                "approved_by",
                "approved_at",
            ]
        )

    def reject(self, reason):
        """
        Keep only the record, for the member to read the reason.

        Call it in a transaction, with the row locked. The public image of an
        older upload goes too, unless the staff already use it on the site.
        """
        image = self.image
        if image and other_uses(image, self):
            image = None
        self.discard_files()
        self.discard_position()
        self.rejection_reason = reason
        if image:
            self.image = None
        self.save(
            update_fields=[
                "image",
                "file",
                "preview",
                *self.POSITION_FIELDS,
                "rejection_reason",
            ]
        )
        # After the save: deleting a linked image would delete the upload too.
        if image:
            image.delete()

    def read_preview(self):
        """
        Return a small WebP copy of a pending photo, made at the first request.

        Call it in a transaction, with the row locked: a decision taken at the
        same time must find the new file, to delete it.
        """
        if not self.preview:
            with self.source_file.open("rb") as photo:
                content = photo_preview(photo)
            self.preview.save(f"{self.pk}.webp", ContentFile(content), save=False)
            self.save(update_fields=["preview"])
        with self.preview.open("rb") as preview:
            return preview.read()

    def discard_files(self):
        """Empty the private files, to be saved by the caller; delete on commit."""
        for name in ("file", "preview"):
            private = getattr(self, name)
            if private:
                transaction.on_commit(partial(private.storage.delete, private.name))
                setattr(self, name, "")
