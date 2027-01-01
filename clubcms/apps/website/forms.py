"""
Forms for partner verification, gallery photo upload, and press.
"""

import re

from django import forms
from django.conf import settings
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from wagtail.models import Locale

from apps.core.antispam import AntispamMixin
from apps.core.demo import uploads
from apps.core.held_photos import (
    STOP,
    HeldPhoto,
    HeldPhotosInput,
    clean_or_reduce,
    hold_for,
    undecided_error,
)
from apps.core.images import PHOTO_MIME_TYPES, read_position, validate_photo
from apps.core.page_access import visible_pages
from apps.website.captcha import CaptchaMixin
from apps.website.models.snippets import PhotoTag
from apps.website.models.pages import EventDetailPage


# ---------------------------------------------------------------------------
# Verification form
# ---------------------------------------------------------------------------

VERIFICATION_TYPE_CHOICES = [
    ("display_name", _("Name")),  # the display name, or the full name that the card shows
    ("city", _("City")),
    ("phone", _("Phone")),
]


class VerificationForm(forms.Form):
    """
    Form for partner owners to verify a member's card.

    Requires the card number and a secondary factor (display name, city,
    or phone) for two-factor-style verification.
    """

    card_number = forms.CharField(
        max_length=50,
        label=_("Card number"),
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": _("Enter member card number"),
            "autocomplete": "off",
        }),
    )
    verification_type = forms.ChoiceField(
        choices=VERIFICATION_TYPE_CHOICES,
        label=_("Verification type"),
        help_text=_("Select which piece of information to verify against."),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    verification_value = forms.CharField(
        max_length=100,
        label=_("Verification value"),
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": _("Enter the value to verify"),
            "autocomplete": "off",
        }),
    )


# ---------------------------------------------------------------------------
# Photo upload form
# ---------------------------------------------------------------------------

class MultiFileInput(HeldPhotosInput):
    """File input widget that accepts multiple files."""
    allow_multiple_selected = True


class MultiFileField(forms.FileField):
    """File field that handles multiple uploaded files."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultiFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if not data:
            single_clean(None, initial)  # an error, if the field is required
            result = []
        elif isinstance(data[0], HeldPhoto):
            result = data
        elif isinstance(data, (list, tuple)):
            result = [single_clean(d, initial) for d in data]
        else:
            result = [single_clean(data, initial)]
        return result


MAX_BATCH_SIZE = 20
# All the photos together. The nginx files in deploy/ accept 1 MB more, for the rest of
# the form. A higher limit would let anyone send large requests to every page.
MAX_BATCH_MB = 20
TOO_LARGE_IN_ALL = _(
    "The files are larger than %(max)d MB in all. Choose fewer photos, or smaller ones."
)


class PhotoUploadForm(forms.Form):
    """
    Form for active members to upload gallery photos.

    Supports batch uploads of up to 20 files at a time.
    Validates file size (max 10 MB, and 20 MB in all) and MIME type server-side.
    """

    photos = MultiFileField(
        label=_("Photos"),
        help_text=_(
            "Select up to 20 images (JPG, PNG, WebP, AVIF or GIF), max 10 MB each and "
            "20 MB in all."
        ),
        widget=MultiFileInput(attrs={"accept": ",".join(PHOTO_MIME_TYPES)}),
    )
    title_prefix = forms.CharField(
        max_length=100,
        required=False,
        label=_("Title prefix"),
        help_text=_("Optional prefix added to each photo title."),
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": _("e.g. Summer Rally 2025"),
        }),
    )
    event = forms.ModelChoiceField(
        queryset=EventDetailPage.objects.none(),
        required=False,
        label=_("Event"),
        help_text=_("Optionally link photos to an event."),
        empty_label=_("-- No event --"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    tags = forms.ModelMultipleChoiceField(
        queryset=PhotoTag.objects.all().order_by("name"),
        required=False,
        label=_("Tags"),
        widget=forms.CheckboxSelectMultiple,
    )
    keep_position = forms.BooleanField(
        required=False,
        label=_("Keep the place where these photos were taken"),
        help_text=_(
            "Only you and the photo moderators see it, and you can delete it at "
            "any time from your uploads. If you do not tick this box, the place "
            "is not stored."
        ),
    )

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_mb = MAX_BATCH_MB
        if settings.DEMO_SITE:  # with lower limits, see uploads.py
            text = _("At most %(max)d photos at a time (JPG, PNG, WebP, AVIF or GIF).")
            text %= {"max": settings.DEMO_UPLOAD_MAX_FILES}
            self.fields["photos"].help_text = uploads.help_for_photos(text)
            self.max_mb = settings.DEMO_PHOTO_MAX_MB * settings.DEMO_UPLOAD_MAX_FILES
        # static/js/upload-size.js says it before the browser sends the files.
        self.fields["photos"].widget.attrs.update({
            "data-max-bytes": self.max_mb * 1024 * 1024,
            "data-too-large": TOO_LARGE_IN_ALL % {"max": self.max_mb},
        })
        if request is not None:
            hold_for(self, request.user)
            events = visible_pages(EventDetailPage.objects.order_by("-start_date"), request)
            # Each event once: in the language of the page, or in the one it has
            language = Locale.get_active()
            here = events.filter(locale=language).order_by().values("translation_key")
            self.fields["event"].queryset = events.filter(
                Q(locale=language) | ~Q(translation_key__in=here)
            )

    def clean_photos(self):
        files = self.cleaned_data.get("photos", [])

        if len(files) > MAX_BATCH_SIZE:
            raise forms.ValidationError(
                _("You can upload a maximum of %(max)d files at a time."),
                params={"max": MAX_BATCH_SIZE},
            )

        sent = [f for f in files if not isinstance(f, HeldPhoto)]
        if sum(f.size for f in sent) > self.max_mb * 1024 * 1024:
            raise forms.ValidationError(TOO_LARGE_IN_ALL, params={"max": self.max_mb})
        for f in sent:
            validate_photo(f)

        return files

    def clean(self):
        cleaned_data = super().clean()
        # The files to store, in the same order as "photos". Made here because
        # a damaged photo is only found by reading all of it.
        photos = cleaned_data.get("photos", [])
        keep_position = cleaned_data.get("keep_position")
        try:
            if photos and isinstance(photos[0], HeldPhoto):
                photos, files, positions = self._answered(photos)
            else:
                files, positions = self._clean_files(photos, keep_position)
        except forms.ValidationError as error:
            self.add_error("photos", error)
            return cleaned_data
        cleaned_data["photos"] = photos
        cleaned_data["photo_files"] = files
        # A place that was not read the first time stays unknown: only the clean
        # copies of the photos are on hold.
        cleaned_data["positions"] = positions if keep_position else [None] * len(photos)
        return cleaned_data

    def _clean_files(self, photos, keep_position):
        """If one photo would lose something, all of them wait for the answer."""
        positions = [read_position(f) if keep_position else None for f in photos]
        cleaned = [clean_or_reduce(f) for f in photos]
        if any(loss for _file, loss in cleaned):
            widget = self.fields["photos"].widget
            widget.held = [
                HeldPhoto.store(file, photo.name, loss, position, widget.owner)
                for photo, (file, loss), position in zip(photos, cleaned, positions)
            ]
            raise undecided_error()
        return [file for file, _loss in cleaned], positions

    def _answered(self, held):
        photos = [photo for photo in held if photo.choice != STOP]
        if not photos:
            raise forms.ValidationError(
                _("You left out every photo. Choose the ones to send.")
            )
        files = [photo.open() for photo in photos]
        return photos, files, [photo.position for photo in photos]


# ---------------------------------------------------------------------------
# Newsletter forms
# ---------------------------------------------------------------------------


class NewsletterSubscribeForm(CaptchaMixin, AntispamMixin, forms.Form):
    """Subscribe to newsletter — public, no login required."""

    email = forms.EmailField(
        label=_("Email address"),
        widget=forms.EmailInput(attrs={
            "placeholder": _("Enter your email"),
            "class": "block-newsletter-signup__input",
            "aria-required": "true",
        }),
    )
    categories = forms.ModelMultipleChoiceField(
        queryset=None,
        required=False,
        label=_("Topics of interest"),
        widget=forms.CheckboxSelectMultiple,
        help_text=_("Select the categories you are interested in."),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.website.models.newsletter import NewsletterCategory

        self.fields["categories"].queryset = NewsletterCategory.objects.all()


class NewsletterUnsubscribeForm(AntispamMixin, forms.Form):
    """Unsubscribe from newsletter — public, no login required."""

    email = forms.EmailField(
        label=_("Email address"),
        widget=forms.EmailInput(attrs={
            "placeholder": _("Enter your email"),
            "class": "block-newsletter-signup__input",
            "aria-required": "true",
        }),
    )


# ---------------------------------------------------------------------------
# Contact form
# ---------------------------------------------------------------------------


class SingleLineField(forms.CharField):
    """Text that can go in an email header: control characters become spaces."""

    def to_python(self, value):
        value = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", super().to_python(value))
        return " ".join(value.split())


class MessageField(forms.CharField):
    """Long text, where a line break counts as one character, as in the browser."""

    widget = forms.Textarea

    def to_python(self, value):
        return super().to_python(value).replace("\r\n", "\n")


class ContactForm(CaptchaMixin, AntispamMixin, forms.Form):
    """Message to the club: public, no login required."""

    name = SingleLineField(
        label=_("Name"),
        max_length=150,
        widget=forms.TextInput(
            attrs={"class": "page-contact__input", "autocomplete": "name"}
        ),
    )
    email = forms.EmailField(
        label=_("Email"),
        widget=forms.EmailInput(
            attrs={"class": "page-contact__input", "autocomplete": "email"}
        ),
    )
    subject = SingleLineField(
        label=_("Subject"),
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={"class": "page-contact__input", "autocomplete": "off"}
        ),
    )
    message = MessageField(
        label=_("Message"),
        max_length=5000,
        help_text=_("At most 5000 characters."),
        widget=forms.Textarea(attrs={"class": "page-contact__textarea", "rows": 6}),
    )
