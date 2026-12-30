"""
Photos that wait for the answer of the person who sends them.

A photo that can only be used with a loss is never published without asking. A
browser does not send a file twice by itself, so the site keeps what it would use,
already without metadata, in the private storage. The page holds a signed
reference to it and works without JavaScript. A daily job deletes the old files.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files import File
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.images import (
    LOSSES,
    PHOTO_MIME_TYPES,
    PictureLoss,
    clean_photo,
    validate_photo,
)
from apps.core.storage import PrivateMediaStorage

FOLDER = "held_photos"
MAX_AGE = timedelta(days=1)
SALT = "apps.core.held_photos"
GO, STOP = "go", "stop"


def undecided_error():
    return ValidationError(
        _("Nothing was uploaded yet: read the note about the file and choose."),
        code="undecided",
    )


@dataclass
class HeldPhoto:
    path: str  # in the private storage
    name: str  # of the file that the person sent
    loss: str = ""  # a key of LOSSES, or "" if nothing is lost
    position: tuple | None = None  # only if the person asked to keep it
    choice: str = ""

    @classmethod
    def store(cls, photo, name, loss="", position=None):
        path = PrivateMediaStorage().save(f"{FOLDER}/{photo.name}", photo)
        return cls(path, name, loss, position)

    @classmethod
    def from_token(cls, token, choice=""):
        try:
            path, name, loss, position = signing.loads(token, salt=SALT, max_age=MAX_AGE)
        except signing.BadSignature:  # changed, or too old
            return cls("", "", choice=choice)
        position = position and tuple(Decimal(value) for value in position)
        return cls(path, name, loss, position, choice)

    @property
    def token(self):
        position = self.position and [str(value) for value in self.position]
        return signing.dumps([self.path, self.name, self.loss, position], salt=SALT)

    @property
    def notice(self):
        return LOSSES[self.loss] % {"name": self.name} if self.loss else ""

    def open(self, name=""):
        """Return the file, or raise ValidationError without an answer or a file."""
        if self.path and self.loss and self.choice != GO:
            raise undecided_error()
        try:
            photo = PrivateMediaStorage().open(self.path)
        except OSError:
            raise ValidationError(
                _("The file is no longer on hold. Choose it again."), code="expired"
            ) from None
        return File(photo.file, name=name or Path(self.path).name)


def clean_or_reduce(photo):
    """Return the clean photo, and the key in LOSSES of what it lost, or ""."""
    try:
        return clean_photo(photo), ""
    except PictureLoss as error:
        return clean_photo(photo, first_picture_only=True), error.code


def delete_old_held_photos():
    """Daily job: delete the photos whose reference is too old to be used."""
    storage = PrivateMediaStorage()
    if not storage.exists(FOLDER):
        return
    for name in storage.listdir(FOLDER)[1]:
        path = f"{FOLDER}/{name}"
        if storage.get_modified_time(path) < timezone.now() - MAX_AGE:
            storage.delete(path)


class HeldPhotosInput(forms.FileInput):
    """A file input that also shows the photos on hold, with a question for each."""

    held = ()

    def value_from_datadict(self, data, files, name):
        """Return the new files, or else the photos on hold with the answers."""
        value = super().value_from_datadict(data, files, name)
        if value or not hasattr(data, "getlist"):
            return value
        tokens = data.getlist(f"{name}-held")
        if not tokens:
            return value
        self.held = [
            HeldPhoto.from_token(token, data.get(f"{name}-choice-{number}", ""))
            for number, token in enumerate(tokens)
        ]
        return self.held if self.allow_multiple_selected else self.held[0]

    def use_required_attribute(self, initial):
        return super().use_required_attribute(initial) and not self.held

    def render(self, name, value, attrs=None, renderer=None):
        html = super().render(name, value, attrs, renderer)
        # Without a path the reference was not valid: there is nothing to show.
        held = [photo for photo in self.held if photo.path]
        if not held:
            return html
        context = {
            "name": name,
            "id": (attrs or {}).get("id") or name,
            "held": held,
            "ready": sum(not photo.loss for photo in held),
        }
        return html + render_to_string("includes/held_photos.html", context)


class HoldPhotoMixin:
    """For a field with one photo: ask before a loss, then use the photo on hold."""

    keep_name = False

    def clean(self, data, initial=None):
        if not isinstance(data, HeldPhoto):
            return super().clean(data, initial)
        if data.choice == STOP:
            return super().clean(None, initial)
        return data.open(data.name if self.keep_name else "")

    def has_changed(self, initial, data):
        # Or Wagtail would delete the present file of the image.
        if isinstance(data, HeldPhoto) and data.choice == STOP:
            return False
        return super().has_changed(initial, data)

    def clean_or_hold(self, photo):
        cleaned, loss = clean_or_reduce(photo)
        if not loss:
            return cleaned
        self.widget.held = [HeldPhoto.store(cleaned, photo.name, loss)]
        raise undecided_error()


class PhotoField(HoldPhotoMixin, forms.FileField):
    """One photo of a member, cleaned."""

    widget = HeldPhotosInput

    def widget_attrs(self, widget):
        return {**super().widget_attrs(widget), "accept": ",".join(PHOTO_MIME_TYPES)}

    def to_python(self, data):
        photo = super().to_python(data)
        if photo is None:
            return None
        validate_photo(photo)
        return self.clean_or_hold(photo)
