"""
Forms for the events app.

Provides EventRegistrationForm for authenticated users and
GuestRegistrationForm for non-logged-in visitors.
"""

from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator, validate_email
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _, gettext

from apps.core.antispam import AntispamMixin
from apps.core.forms_helpers import _apply_wcag_attrs
from apps.core.mail import with_email_note
from apps.core.phones import validate_phone
from apps.events.models import EventRegistration
from apps.events.utils import MAX_GUESTS


# ---------------------------------------------------------------------------
# 1. EventRegistrationForm — for authenticated users
# ---------------------------------------------------------------------------


class EventRegistrationForm(forms.ModelForm):
    """
    Form for authenticated users to register for an event.

    Includes optional passenger/companion fields and, if the event has a price
    and the club has written its conditions of sale, the box to accept them.
    The view stores which text was accepted: see apps/events/conditions.py.

    The passenger is always typed by hand. The link to a member
    (passenger_member) is set only in the admin: a list or a search here
    would tell who is registered on the site.
    """

    accept_terms = forms.BooleanField(
        required=True,
        label="",  # set dynamically in __init__
        help_text=_("Read them before you register: the text opens in a new tab."),
        error_messages={"required": _("Accept the conditions of sale to register.")},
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
            "passenger_emergency_contact": _("Emergency contact"),
        }
        help_texts = {
            "guests": _(
                "Number of extra people coming with you (not counting yourself "
                "or your passenger). Example: 2"
            ),
            "guest_names": _(
                "Write one guest on each line. Example: Mario Rossi on the first line, "
                "Lucia Bianchi on the second."
            ),
            "notes": _(
                "If you have a food intolerance, write only that there is one. "
                "Tell the organisers the details in person."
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
            "notes": forms.Textarea(attrs={"rows": 3}),
            "passenger_email": forms.EmailInput(),
            "passenger_phone": forms.TextInput(attrs={
                "placeholder": "+39 333 1234567",
            }),
            "passenger_emergency_contact": forms.TextInput(attrs={
                "placeholder": "Anna Verdi +39 340 7654321",
            }),
        }

    def __init__(self, *args, **kwargs):
        self.event_page = kwargs.pop("event_page", None)
        self.user = kwargs.pop("user", None)
        self.conditions = kwargs.pop("conditions", None)
        conditions_url = kwargs.pop("conditions_url", "")
        super().__init__(*args, **kwargs)

        if conditions_url:
            terms = gettext(
                "I accept the <a href='%(url)s' target='_blank' rel='noopener'>"
                "conditions of sale</a>"
            )
            self.fields["accept_terms"].label = mark_safe(terms % {"url": escape(conditions_url)})
        else:
            # Nothing to read, so nothing to accept.
            del self.fields["accept_terms"]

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
            "passenger_emergency_contact",
        ]
        for field_name in passenger_fields:
            if field_name in self.fields:
                self.fields[field_name].required = False

        # --- WCAG 2.2 enhancements (GAP-11..16) ---
        _apply_wcag_attrs(self)

    def ask_for_the_terms_again(self):
        """The text has changed: the tick was for another one."""
        self.add_error(
            "accept_terms",
            _(
                "The conditions of sale have changed since you opened this page. "
                "Read them and confirm again."
            ),
        )
        self.data = self.data.copy()
        self.data.pop("accept_terms", None)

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
            # Not validators of the fields: without the passenger the fields are hidden.
            checks = {"passenger_email": validate_email, "passenger_phone": validate_phone}
            for name, validate in checks.items():
                if cleaned_data.get(name):
                    try:
                        validate(cleaned_data[name])
                    except forms.ValidationError as error:
                        self.add_error(name, error)
        else:
            # Hidden fields, which the person can neither see nor correct
            for name in self.fields:
                if name.startswith("passenger_"):
                    self.errors.pop(name, None)
                    cleaned_data[name] = ""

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
