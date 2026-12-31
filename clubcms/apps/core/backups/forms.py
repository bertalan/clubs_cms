"""The settings of the backups, and the proof that the recovery key is on paper."""

import re
from urllib.parse import urlsplit

import httpx
from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.backups.models import BackupSettings, Destination
from apps.core.secret_field import is_unreadable

THIS_COMPUTER = ("localhost", "127.0.0.1", "::1")
CONFIRMED_BY = 8  # characters at the end of the recovery key


class LinkedField(forms.BoundField):
    """Wagtail links a field to its help only. This one is linked to its error too."""

    @property
    def error_id(self):
        return f"{self.id_for_label}-errors"

    def as_widget(self, widget=None, attrs=None, only_initial=False):
        attrs = dict(attrs or {})
        if self.errors:
            ids = [attrs.get("aria-describedby"), self.error_id]
            attrs["aria-describedby"] = " ".join(filter(None, ids))
        return super().as_widget(widget, attrs, only_initial)


class BackupSettingsForm(forms.ModelForm):
    bound_field_class = LinkedField

    class Meta:
        model = BackupSettings
        fields = [
            "destination", "frequency", "keep",
            "s3_endpoint", "s3_region", "s3_bucket", "s3_folder", "s3_key_id", "s3_secret",
        ]

    general = ("destination", "frequency", "keep")

    def __init__(self, *args, testing=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.testing = testing

    @property
    def general_fields(self):
        return [self[name] for name in self.general]

    @property
    def cloud_fields(self):
        return [self[name] for name in self.fields if name not in self.general]

    def clean_s3_endpoint(self):
        address = self.cleaned_data["s3_endpoint"].strip().rstrip("/")
        if not address:
            return ""
        try:
            parts = urlsplit(address)
            host, _port = parts.hostname, parts.port
            # What the client of the service would refuse later.
            httpx.URL(address)
            (host or "").encode("idna")
        except (ValueError, httpx.InvalidURL):
            host = None
        if not host or parts.username or parts.path or parts.query or parts.fragment:
            raise forms.ValidationError(
                _("Write only the address of the service, for example https://s3.example.com")
            )
        # The keys never travel, but the names of the files and the key ID do.
        if parts.scheme != "https" and not (parts.scheme == "http" and host in THIS_COMPUTER):
            raise forms.ValidationError(_("The address must begin with https://"))
        return address

    def _simple(self, name, pattern, message):
        value = self.cleaned_data[name].strip().strip("/")
        if value and not re.fullmatch(pattern, value):
            raise forms.ValidationError(message)
        return value

    def clean_s3_region(self):
        return self._simple(
            "s3_region", r"[a-z0-9-]+", _("Use only small letters, digits and hyphens.")
        )

    def clean_s3_bucket(self):
        return self._simple(
            "s3_bucket", r"[A-Za-z0-9][A-Za-z0-9._-]{1,61}[A-Za-z0-9]",
            _("This is not the name of a bucket. It has no spaces, accents or slashes."),
        )

    def clean_s3_folder(self):
        return self._simple(
            "s3_folder", r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*",
            _("Use only letters without accents, digits, hyphens and slashes."),
        )

    def clean_s3_key_id(self):
        return self._simple("s3_key_id", r"[\x21-\x7e]+", _("The key ID has no spaces."))

    def clean(self):
        values = super().clean()
        cloud = values.get("destination") == Destination.S3
        started = any(values.get(name) for name in ("s3_endpoint", "s3_bucket", "s3_key_id"))
        if cloud or (self.testing and started):
            self._require_cloud(values)
        if cloud and not (self.instance.recovery_key or is_unreadable(self.instance.recovery_key)):
            self.add_error(
                "destination",
                _("First create the recovery key, below, and confirm that you have it."),
            )
        elif cloud and is_unreadable(self.instance.recovery_key):
            self.add_error(
                "destination",
                _("The site can no longer read the recovery key. Create a new one, below."),
            )
        return values

    def _require_cloud(self, values):
        def need(name, message):
            if not values.get(name) and name not in self.errors:
                self.add_error(name, message)

        need("s3_bucket", _("Write the name of the bucket."))
        need("s3_key_id", _("Write the key ID."))
        if not values.get("s3_endpoint"):
            need("s3_region", _("For Amazon S3 the region is needed."))
        # None means that the saved one stays.
        typed = values.get("s3_secret")
        if not (self.instance.s3_secret if typed is None else typed) and "s3_secret" not in self.errors:
            self.add_error("s3_secret", _("Type the secret key."))

    def save(self, commit=True):
        settings = self.instance
        if {"destination", "frequency"} & set(self.changed_data):
            # The wait for the next copy begins now.
            settings.active_since = timezone.now()
        return super().save(commit)


class EndPauseForm(forms.Form):
    bound_field_class = LinkedField

    is_real = forms.BooleanField(
        label=_("This is the real site, not a test"),
        error_messages={
            "required": _("Tick the box if this is the real site. If it is not, go back.")
        },
    )


class ConfirmKeyForm(forms.Form):
    bound_field_class = LinkedField

    """Who has not written the key down cannot type how it ends."""

    ending = forms.CharField(
        label=_("The last eight characters of the key"),
        help_text=_("Copy them from the paper, or from where you keep the key. Hyphens do not count."),
        widget=forms.TextInput(
            attrs={"autocomplete": "off", "autocapitalize": "characters", "spellcheck": "false"}
        ),
    )

    def __init__(self, *args, key, **kwargs):
        super().__init__(*args, **kwargs)
        self.key = key

    def clean_ending(self):
        def simple(text):
            return re.sub(r"[\s-]", "", text).upper()

        value = self.cleaned_data["ending"]
        # The whole key is good too.
        if len(simple(value)) < CONFIRMED_BY or not simple(self.key).endswith(simple(value)):
            raise forms.ValidationError(_("The key does not end like this. Check the paper."))
        return value
