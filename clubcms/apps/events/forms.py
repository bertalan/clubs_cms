"""
Forms for the events app.

Provides EventRegistrationForm for authenticated users and
GuestRegistrationForm for non-logged-in visitors.
"""

from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _, gettext

from apps.core.antispam import AntispamMixin
from apps.core.forms_helpers import _apply_wcag_attrs
from apps.core.mail import with_email_note
from apps.events.models import EventRegistration
from apps.events.utils import MAX_GUESTS


def _privacy_url():
    """Return the URL of the live PrivacyPage, falling back to '/privacy/'."""
    try:
        from apps.website.models import PrivacyPage
        page = PrivacyPage.objects.live().first()
        if page:
            return page.url
    except Exception:
        pass
    return "/privacy/"


# ---------------------------------------------------------------------------
# 1. EventRegistrationForm — for authenticated users
# ---------------------------------------------------------------------------


class EventRegistrationForm(forms.ModelForm):
    """
    Form for authenticated users to register for an event.

    Includes optional passenger/companion fields and a required
    accept_terms checkbox (not persisted to the model).

    The passenger is always typed by hand. The link to a member
    (passenger_member) is set only in the admin: a list or a search here
    would tell who is registered on the site.
    """

    accept_terms = forms.BooleanField(
        required=True,
        label="",  # set dynamically in __init__
        help_text=_("You must accept the terms to register."),
    )

    class Meta:
        model = EventRegistration
        fields = [
            "guests",
            "guest_names",
            "notes",
            "has_passenger",
            "passenger_first_name",
            "passenger_last_name",
            "passenger_email",
            "passenger_phone",
            "passenger_fiscal_code",
            "passenger_birth_date",
            "passenger_emergency_contact",
        ]
        labels = {
            "guests": _("Additional guests"),
            "guest_names": _("Guest names"),
            "notes": _("Notes"),
            "has_passenger": _("I have a passenger / companion"),
            "passenger_first_name": _("Passenger first name"),
            "passenger_last_name": _("Passenger last name"),
            "passenger_email": _("Passenger email"),
            "passenger_phone": _("Passenger phone"),
            "passenger_fiscal_code": _("Fiscal code (Codice Fiscale)"),
            "passenger_birth_date": _("Passenger date of birth"),
            "passenger_emergency_contact": _("Emergency contact"),
        }
        help_texts = {
            "guests": _(
                "Number of extra people coming with you (not counting yourself "
                "or your passenger). Example: 2"
            ),
            "guest_names": _(
                "List each guest on a separate line. "
                "Example:\nMario Rossi\nLucia Bianchi"
            ),
            "notes": _(
                "Allergies, dietary needs, special requests, or anything the "
                "organizers should know."
            ),
            "has_passenger": _(
                "Check this if someone will ride with you as a passenger on "
                "your motorcycle."
            ),
            "passenger_first_name": _("Example: Marco"),
            "passenger_last_name": _("Example: Verdi"),
            "passenger_email": _("Example: marco.verdi@example.com"),
            "passenger_phone": _(
                "Include country prefix. Example: +39 333 1234567"
            ),
            "passenger_fiscal_code": _(
                "Italian tax identification code, 16 characters. "
                "Example: VRDMRC85M01H501Z"
            ),
            "passenger_birth_date": _("Example: 1985-08-01"),
            "passenger_emergency_contact": _(
                "Name and phone number to call in case of emergency. "
                "Example: Anna Verdi +39 340 7654321"
            ),
        }
        widgets = {
            "guests": forms.NumberInput(attrs={
                "min": "0",
                "max": str(MAX_GUESTS),
                "placeholder": "0",
            }),
            "guest_names": forms.Textarea(attrs={
                "rows": 3,
                "placeholder": "Mario Rossi\nLucia Bianchi",
            }),
            "notes": forms.Textarea(attrs={
                "rows": 3,
                "placeholder": "e.g. vegetarian meal, wheelchair access...",
            }),
            "passenger_birth_date": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "passenger_phone": forms.TextInput(attrs={
                "placeholder": "+39 333 1234567",
            }),
            "passenger_fiscal_code": forms.TextInput(attrs={
                "maxlength": "16",
                "placeholder": "VRDMRC85M01H501Z",
                "style": "text-transform: uppercase;",
            }),
            "passenger_emergency_contact": forms.TextInput(attrs={
                "placeholder": "Anna Verdi +39 340 7654321",
            }),
        }

    def __init__(self, *args, **kwargs):
        self.event_page = kwargs.pop("event_page", None)
        self.user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        # Build accept_terms label with the correct i18n privacy URL
        url = _privacy_url()
        self.fields["accept_terms"].label = mark_safe(
            gettext("I accept the <a href='%(url)s' target='_blank' rel='noopener'>terms and conditions</a>")
            % {"url": url}
        )

        # The browser limits are not enough: -1 guests would make the total 0
        self.fields["guests"].validators += [
            MinValueValidator(0),
            MaxValueValidator(MAX_GUESTS),
        ]

        # Passenger fields are not required by default
        passenger_fields = [
            "passenger_first_name",
            "passenger_last_name",
            "passenger_email",
            "passenger_phone",
            "passenger_fiscal_code",
            "passenger_birth_date",
            "passenger_emergency_contact",
        ]
        for field_name in passenger_fields:
            if field_name in self.fields:
                self.fields[field_name].required = False

        # --- WCAG 2.2 enhancements (GAP-11..16) ---
        _apply_wcag_attrs(self)

    def clean(self):
        cleaned_data = super().clean()
        has_passenger = cleaned_data.get("has_passenger", False)

        if has_passenger:
            if not cleaned_data.get("passenger_first_name"):
                self.add_error(
                    "passenger_first_name",
                    _("Passenger first name is required."),
                )
            if not cleaned_data.get("passenger_last_name"):
                self.add_error(
                    "passenger_last_name",
                    _("Passenger last name is required."),
                )

        return cleaned_data


# ---------------------------------------------------------------------------
# 2. GuestRegistrationForm — for non-authenticated users
# ---------------------------------------------------------------------------


class GuestRegistrationForm(AntispamMixin, EventRegistrationForm):
    """
    Extended registration form for guest (non-authenticated) users.

    Adds required first_name, last_name, and email fields that are
    stored directly on the EventRegistration record.

    Includes AntispamMixin (honeypot + timestamp check) to protect
    against automated bot submissions (OWASP H-5).
    """

    first_name = forms.CharField(
        max_length=150,
        required=True,
        label=_("First name"),
        help_text=_("Your legal first name. Example: Maria"),
        widget=forms.TextInput(attrs={"placeholder": "Maria"}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=True,
        label=_("Last name"),
        help_text=_("Your family name. Example: Rossi"),
        widget=forms.TextInput(attrs={"placeholder": "Rossi"}),
    )
    email = forms.EmailField(
        required=True,
        label=_("Email"),
        help_text=with_email_note(_("We will send your registration confirmation here.")),
        widget=forms.EmailInput(attrs={"placeholder": "maria.rossi@example.com"}),
    )

    class Meta(EventRegistrationForm.Meta):
        fields = [
            "first_name",
            "last_name",
            "email",
        ] + EventRegistrationForm.Meta.fields

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip()
        if not email:
            raise forms.ValidationError(_("Email is required for guest registrations."))
        return email
