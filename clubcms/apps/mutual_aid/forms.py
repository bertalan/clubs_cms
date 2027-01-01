"""
Mutual Aid forms.
"""

from django import forms
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from apps.core.antispam import AntispamMixin
from apps.core.forms_helpers import _apply_wcag_attrs
from apps.core.phones import validate_phone
from apps.mutual_aid.areas import OTHER_AREAS
from apps.mutual_aid.geo import AREA_ERROR_KM, parse_coordinates
from apps.mutual_aid.models import AidPrivacySettings, AidRequest
from apps.website.captcha import CaptchaMixin
from apps.website.forms import MessageField, SingleLineField


class AidRequestForm(forms.ModelForm):
    """
    Request for help from one member to another.

    Excludes fields managed by the system (helper, area, status).
    """

    class Meta:
        model = AidRequest
        fields = [
            "requester_name",
            "requester_phone",
            "requester_email",
            "issue_type",
            "description",
            "location",
            "urgency",
        ]
        field_classes = {
            "requester_name": SingleLineField,
            "requester_phone": SingleLineField,
            "location": SingleLineField,
            "description": MessageField,
        }
        widgets = {
            "requester_name": forms.TextInput(attrs={
                "placeholder": _("Your name"),
            }),
            "requester_phone": forms.TextInput(attrs={
                "type": "tel",
                "placeholder": _("Phone number"),
            }),
            "requester_email": forms.EmailInput(attrs={
                "placeholder": _("Email address"),
            }),
            "description": forms.Textarea(attrs={
                "rows": 4,
                "placeholder": _("Describe what you need help with..."),
            }),
            "location": forms.TextInput(attrs={
                "placeholder": _("Your current location"),
            }),
        }
        help_texts = {
            "requester_name": _("Name the helper will see in the request."),
            "requester_phone": _("A phone number where you can be reached."),
            "requester_email": _("Email for follow-up communication."),
            "issue_type": _("Select the category that best matches your need."),
            "description": _("Describe your situation. Max 5 000 characters."),
            "location": _("Approximate location where you need help."),
            "urgency": _("How quickly do you need assistance?"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["requester_phone"].validators.append(validate_phone)
        _apply_wcag_attrs(self)

    def clean(self):
        phone, email = (
            self.cleaned_data.get(name) or self.has_error(name)
            for name in ("requester_phone", "requester_email")
        )
        if not (phone or email):
            self.add_error(
                "requester_phone",
                _("Write a phone number or an email address, so that somebody can answer you."),
            )
        return super().clean()

    def clean_description(self):
        description = self.cleaned_data.get("description", "")
        if len(description) > 5000:
            raise forms.ValidationError(
                _("Description must be 5000 characters or fewer.")
            )
        return description


class OpenAidRequestForm(CaptchaMixin, AntispamMixin, AidRequestForm):
    """Request for help of anybody, member or not: it goes to an area, not to a person."""

    # Not a possible name of a town: see areas.py.
    OTHER = "-"

    area = forms.ChoiceField(
        label=_("Where do you need help?"),
        help_text=_("Your request goes to the members who can help in this area."),
    )
    requester_name = SingleLineField(label=_("Your name"), max_length=100)
    requester_phone = SingleLineField(
        label=_("Phone"), max_length=30, required=False, widget=forms.TextInput(attrs={"type": "tel"})
    )
    requester_email = forms.EmailField(label=_("Email"), required=False)
    location = SingleLineField(
        label=_("Location"),
        max_length=255,
        required=False,
        help_text=_("Road, town or anything that helps to find you."),
    )
    description = MessageField(
        label=_("Description"),
        max_length=5000,
        help_text=_("At most 5000 characters."),
        widget=forms.Textarea(attrs={"rows": 5}),
    )

    field_order = [
        "area", "location", "issue_type", "urgency", "description",
        "requester_name", "requester_phone", "requester_email",
    ]  # fmt: skip

    class Meta(AidRequestForm.Meta):
        fields = ["area", *AidRequestForm.Meta.fields]

    def __init__(self, *args, areas, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(area or self.OTHER, area or _("Other areas")) for area in areas]
        if len(choices) > 1:
            choices.insert(0, ("", _("Choose an area")))
        self.fields["area"].choices = choices
        # The field of the contact page: Django ties help and errors to the input.
        for name in self.field_order:
            attrs = self.fields[name].widget.attrs
            attrs.pop("aria-describedby", None)
            attrs["class"] = "page-contact__input"

    def clean_area(self):
        area = self.cleaned_data["area"]
        return OTHER_AREAS if area == self.OTHER else area


class AidPrivacyForm(forms.ModelForm):
    """
    What the members of the club can read about a helper. Only the helper fills it, on the
    page of the availability.

    Without ``show_hours_on_aid``: no page shows the hours.
    """

    # The details that come from the profile, which can be without them
    FROM_PROFILE = {
        "show_phone_on_aid": "phone",
        "show_mobile_on_aid": "mobile",
        "show_email_on_aid": "email",
        "show_photo_on_aid": "photo",
    }

    class Meta:
        model = AidPrivacySettings
        fields = [
            "show_phone_on_aid",
            "show_mobile_on_aid",
            "show_whatsapp_on_aid",
            "show_email_on_aid",
            "show_exact_location",
            "show_photo_on_aid",
            "show_bio_on_aid",
        ]
        help_texts = {
            "show_phone_on_aid": _("Show your landline number in the helper directory."),
            "show_mobile_on_aid": _("Show your mobile number in the helper directory."),
            "show_whatsapp_on_aid": _(
                "Add a WhatsApp button to your helper page. It works only when your mobile "
                "number is shown too and has the country prefix."
            ),
            "show_email_on_aid": _("Show your email address in the helper directory."),
            "show_exact_location": _(
                "Show your exact point on the map of the helpers instead of an approximate area."
            ),
            "show_photo_on_aid": _("Display your profile photo in the helper listing."),
            "show_bio_on_aid": _("Show the notes above in the helper directory."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # What the members see today. Read now: a form with data then changes its instance.
        self.has_position = bool(parse_coordinates(self.instance.user.aid_coordinates))
        self.is_exact = self.instance.show_exact_location
        self.area_km = AREA_ERROR_KM
        for name, detail in self.FROM_PROFILE.items():
            if not getattr(self.instance.user, detail):
                self.fields[name].help_text = format_lazy(
                    "{} {}",
                    self.fields[name].help_text,
                    _("Your profile does not have it yet, so nothing is shown."),
                )
        _apply_wcag_attrs(self)

    def clean(self):
        cleaned = super().clean()
        # Only who turns WhatsApp on now: hiding the mobile must never be refused.
        wants_whatsapp = "show_whatsapp_on_aid" in self.changed_data
        if wants_whatsapp and cleaned["show_whatsapp_on_aid"] and not cleaned["show_mobile_on_aid"]:
            self.add_error(
                "show_whatsapp_on_aid",
                _("Show your mobile number too: the WhatsApp button uses it."),
            )
        return cleaned


class GeoSearchForm(forms.Form):
    """Geolocation search form for the mutual aid helpers page."""

    location = forms.CharField(
        required=False,
        label=_("Location"),
        widget=forms.TextInput(attrs={
            "placeholder": _("City or address…"),
            "autocomplete": "off",
        }),
    )
    lat = forms.FloatField(required=False, widget=forms.HiddenInput())
    lng = forms.FloatField(required=False, widget=forms.HiddenInput())
    radius = forms.IntegerField(
        required=False,
        label=_("Radius (km)"),
        min_value=5,
        max_value=500,
    )
