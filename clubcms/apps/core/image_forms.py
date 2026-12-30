"""
The form of the images that the staff upload in the admin.

Wagtail uses it everywhere: the images section, also with several files at a time,
the chooser of a page, and a new file for an existing image. Not in
``apps.core.images``, because it needs the models.
"""

from django.core.exceptions import ValidationError
from django.utils.text import format_lazy, get_valid_filename
from django.utils.translation import gettext_lazy as _
from wagtail.images.fields import WagtailImageField
from wagtail.images.forms import BaseImageForm

from apps.core.demo import uploads
from apps.core.held_photos import (
    HeldPhotosInput,
    HoldPhotoMixin,
    delete_used,
    hold_for,
)


class CleanImageField(HoldPhotoMixin, WagtailImageField):
    """Take the metadata out of the file, as from the photos of the members."""

    keep_name = True
    default_error_messages = {
        "not_cleaned": _(
            "This file was not uploaded: the place where the photo was taken cannot "
            "be removed from it. Save it again as JPG, PNG or WebP and upload the "
            "new file."
        ),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.help_text = format_lazy(
            "{} {}",
            self.help_text,
            uploads.help_for_photos(
                _("The place where a photo was taken is removed from the file.")
            ),
        )

    def to_python(self, data):
        try:
            file = super().to_python(data)
        except ValidationError:
            raise
        except Exception as exc:  # damaged files raise many different errors
            raise self._not_cleaned() from exc
        if file is None:
            return None
        try:
            photo = self.clean_or_hold(file)
        except ValidationError as exc:
            if exc.code == "undecided":
                raise
            if exc.code != "too_many_pixels":
                raise self._not_cleaned() from exc
            # The page for several files shows this message as HTML.
            exc.params["name"] = get_valid_filename(file.name)
            raise
        # Into the same object: when another field is not valid, Wagtail stores the
        # file of the request, not the one returned here.
        file.file, file.size = photo.file, photo.size
        return file

    def _not_cleaned(self):
        return ValidationError(self.error_messages["not_cleaned"], code="not_cleaned")


class CleanImageForm(BaseImageForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Here, because Wagtail has no setting for the class of this field.
        if "file" in self.fields:
            field = self.fields["file"]
            self.fields["file"] = CleanImageField(
                label=field.label, widget=HeldPhotosInput(field.widget.attrs)
            )
            hold_for(self, kwargs.get("user"))

    def save(self, commit=True):
        image = super().save(commit)
        if commit:
            delete_used(self)
        return image
