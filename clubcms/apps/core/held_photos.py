"""
Photos that wait for the answer of the person who sends them.

A photo that can only be used with a loss is never published without asking. A
browser does not send a file twice by itself, so the site keeps what it would use,
already without metadata, in the private storage. The page holds a signed
reference to it, only for that person, and works without JavaScript. The file is
deleted when it is refused, replaced or used: for the last one, whoever saves a form
calls ``delete_used``. A daily job deletes the files without an answer.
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

from apps.core.demo import uploads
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
    owner: int | None = None  # the user who sent it

    @classmethod
    def store(cls, photo, name, loss="", position=None, owner=None):
        path = PrivateMediaStorage().save(f"{FOLDER}/{photo.name}", photo)
        return cls(path, name, loss, position, owner=owner)

    @classmethod
    def from_token(cls, token, choice="", owner=None):
        try:
            path, name, loss, position, sender = signing.loads(
                token, salt=SALT, max_age=MAX_AGE
            )
        except (signing.BadSignature, ValueError):  # changed, too old, or an old version
            return cls("", "", choice=choice)
        if sender != owner:
            return cls("", "", choice=choice)
        position = position and tuple(Decimal(value) for value in position)
        return cls(path, name, loss, position, choice, owner)

    @property
    def token(self):
        position = self.position and [str(value) for value in self.position]
        return signing.dumps(
            [self.path, self.name, self.loss, position, self.owner], salt=SALT
        )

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

    def delete(self):
        if self.path:
            PrivateMediaStorage().delete(self.path)


def hold_for(form, user):
    """Bind to *user* the photos that this form puts on hold, or takes back."""
    for field in form.fields.values():
        if isinstance(field.widget, HeldPhotosInput):
            field.widget.owner = user.pk if user else None


def delete_used(form):
    """To call after the photos of a valid form are stored in their place."""
    for field in form.fields.values():
        for photo in getattr(field.widget, "held", ()):
            photo.delete()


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
    owner = None

    def value_from_datadict(self, data, files, name):
        """
        Return the new files, or else the photos on hold with the answers.

        The files on hold that are refused or replaced are deleted here: nobody can ask
        for them again, whatever happens to the rest of the form.
        """
        value = super().value_from_datadict(data, files, name)
        if not hasattr(data, "getlist"):
            return value
        tokens = data.getlist(f"{name}-held")
        if not tokens:
            return value
        held = [
            HeldPhoto.from_token(token, data.get(f"{name}-choice-{number}", ""), self.owner)
            for number, token in enumerate(tokens)
        ]
        for photo in held:
            if value or photo.choice == STOP:
                photo.delete()
        if value:
            return value
        self.held = held
        return self.held if self.allow_multiple_selected else self.held[0]

    def use_required_attribute(self, initial):
        return super().use_required_attribute(initial) and not self.held

    def render(self, name, value, attrs=None, renderer=None):
        html = super().render(name, value, attrs, renderer)
        # Without a path the reference was not valid: there is nothing to show.
        held = [photo for photo in self.held if photo.path and photo.choice != STOP]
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
        self.widget.held = [
            HeldPhoto.store(cleaned, photo.name, loss, owner=self.widget.owner)
        ]
        raise undecided_error()


class PhotoField(HoldPhotoMixin, forms.FileField):
    """One photo of a member, cleaned."""

    widget = HeldPhotosInput

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.help_text = uploads.help_for_photos(self.help_text)

    def widget_attrs(self, widget):
        return {**super().widget_attrs(widget), "accept": ",".join(PHOTO_MIME_TYPES)}

    def to_python(self, data):
        photo = super().to_python(data)
        if photo is None:
            return None
        validate_photo(photo)
        return self.clean_or_hold(photo)
