"""
Django ModelForms for the members app.

Provides forms for:
1. RegistrationForm — new member sign-up (allauth or fallback)
2. ProfileForm — edit personal data and address fields
3. PrivacySettingsForm — privacy and directory preferences
4. NotificationPreferencesForm — email/push notification toggles
5. AidAvailabilityForm — mutual-aid availability settings
"""

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from apps.core.forms_helpers import SaveOwnFieldsMixin, _apply_wcag_attrs
from apps.core.held_photos import PhotoField, delete_used, hold_for
from apps.core.mail import with_email_note
from apps.core.phones import validate_phone
from apps.core.positions import clean_position
from apps.members import portraits
from apps.members.access import members_only
from apps.members.signup import AdultDeclarationForm
from apps.notifications.services import usual_email_language
from apps.website import functions
from apps.website.services_subscription import (
    has_verified_address,
    is_subscribed,
    not_sent,
    subscribe_account,
)

FIELDS_OF_FUNCTIONS = {
    functions.NEWSLETTER: ["newsletter"],
    functions.MUTUAL_AID: ["aid_requests"],
    functions.FEDERATION: ["partner_updates", "partner_events", "partner_event_comments"],
}


def _drop_fields_of_functions_off(form):
    """Ask nothing about a function that is off. What a member chose before stays saved."""
    for function, names in FIELDS_OF_FUNCTIONS.items():
        if not functions.is_on(function):
            for name in names:
                form.fields.pop(name, None)


# ---------------------------------------------------------------------------
# 1. Registration Form
# ---------------------------------------------------------------------------

try:
    from allauth.account.forms import SignupForm as _BaseSignupForm

    class RegistrationForm(_BaseSignupForm):
        """
        Registration form extending allauth's SignupForm with
        additional fields for the motorcycle club.
        """

        first_name = forms.CharField(
            max_length=150,
            label=_("First name"),
            help_text=_("Your given name as it appears on official documents."),
            required=True,
        )
        last_name = forms.CharField(
            max_length=150,
            label=_("Last name"),
            help_text=_("Your family name as it appears on official documents."),
            required=True,
        )
        display_name = forms.CharField(
            max_length=100,
            label=_("Display name (nickname)"),
            help_text=_("The name shown publicly. Leave blank to use your real name."),
            required=False,
        )
        newsletter = forms.BooleanField(
            label=_("Subscribe to newsletter"),
            help_text=with_email_note(_(
                "You get an email with a link: the newsletter arrives only after you "
                "follow it and confirm."
            )),
            required=False,
        )

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _drop_fields_of_functions_off(self)
            # The declaration, which comes from AdultDeclarationForm, goes last.
            self.fields["is_adult"] = self.fields.pop("is_adult")
            _apply_wcag_attrs(self)

        def save(self, request):
            user = super().save(request)
            user.first_name = self.cleaned_data["first_name"]
            user.last_name = self.cleaned_data["last_name"]
            user.display_name = self.cleaned_data.get("display_name", "")
            user.save()
            if self.cleaned_data.get("newsletter") and not subscribe_account(request, user):
                messages.error(request, not_sent())
            return user

except ImportError:
    from django.contrib.auth.forms import UserCreationForm

    class RegistrationForm(AdultDeclarationForm, UserCreationForm):
        """
        Fallback registration form using Django's UserCreationForm
        when allauth is not installed.
        """

        first_name = forms.CharField(
            max_length=150,
            label=_("First name"),
            help_text=_("Your given name as it appears on official documents."),
            required=True,
        )
        last_name = forms.CharField(
            max_length=150,
            label=_("Last name"),
            help_text=_("Your family name as it appears on official documents."),
            required=True,
        )
        display_name = forms.CharField(
            max_length=100,
            label=_("Display name (nickname)"),
            help_text=_("The name shown publicly. Leave blank to use your real name."),
            required=False,
        )
        email = forms.EmailField(
            label=_("Email"),
            help_text=with_email_note(
                _("We will send your login credentials to this address.")
            ),
            required=True,
        )

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _apply_wcag_attrs(self)

        class Meta:
            model = get_user_model()
            fields = (
                "username",
                "email",
                "first_name",
                "last_name",
                "display_name",
                "password1",
                "password2",
            )

        def save(self, commit=True):
            user = super().save(commit=False)
            user.email = self.cleaned_data["email"]
            user.first_name = self.cleaned_data["first_name"]
            user.last_name = self.cleaned_data["last_name"]
            user.display_name = self.cleaned_data.get("display_name", "")
            user.adult_declared_on = timezone.localdate()
            if commit:
                user.save()
            return user


# ---------------------------------------------------------------------------
# 2. Profile Form
# ---------------------------------------------------------------------------

class ProfileForm(SaveOwnFieldsMixin, forms.ModelForm):
    """Form for editing personal data, the photo and address fields."""

    # Not the column "photo": the file becomes an image only when everything is valid.
    new_photo = PhotoField(
        required=False,
        label=_("Choose a photo"),
        help_text=_(
            "Your photo appears only where you allow it, for example in the member directory or on "
            "your public profile. If you have already turned them on, it appears there at once. The "
            "site removes the place where it was taken."
        ),
    )
    remove_photo = forms.BooleanField(required=False, label=_("Remove the photo"))

    class Meta:
        model = get_user_model()
        fields = [
            "first_name",
            "last_name",
            "display_name",
            "phone",
            "mobile",
            "bio",
            "email_language",
            # Address fields
            "address",
            "city",
            "province",
            "postal_code",
            "country",
        ]
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 4}),
            "province": forms.TextInput(attrs={"maxlength": 2}),
            "postal_code": forms.TextInput(attrs={"maxlength": 5}),
            "country": forms.TextInput(attrs={"maxlength": 2}),
        }
        # Member-facing help, kept here so the model help can address staff.
        help_texts = {
            "display_name": _(
                "Choose a nickname that will be shown publicly instead of your real "
                "name."
            ),
            "phone": _("Landline number with country prefix. Example: +39 02 1234567"),
            "mobile": _("Mobile number with country prefix. Example: +39 333 1234567"),
            "bio": _(
                "A short description about yourself. Visible on your profile page."
            ),
            "email_language": with_email_note(
                _("The emails and the notifications of the site reach you in this language.")
            ),
            "address": _("Street address. Example: Via Roma 42"),
            "city": _("City or town of residence."),
            "province": _("Two-letter province code. Example: MI"),
            "postal_code": _("5-digit postal code. Example: 20100"),
            "country": _("Two-letter country code (ISO 3166-1). Example: IT"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("phone", "mobile"):
            self.fields[name].validators.append(validate_phone)
        usual = dict(settings.LANGUAGES)[usual_email_language(self.instance)]
        self.fields["email_language"].choices = [
            ("", _("Automatic: %(language)s") % {"language": usual}),
            *settings.LANGUAGES,
        ]
        # It is online at once, and nobody checks it before. Everybody can remove the own one.
        self.photo_refusal = members_only(
            self.instance,
            _("Only members with an active membership can add a profile photo."),
        )
        if self.photo_refusal:
            del self.fields["new_photo"]
        if not self.instance.photo_id:
            del self.fields["remove_photo"]
        hold_for(self, self.instance)
        _apply_wcag_attrs(self)

    def save(self, commit=True):
        member = super().save(commit)
        photo = self.cleaned_data.get("new_photo")
        if commit and (photo or self.cleaned_data.get("remove_photo")):
            portraits.change(member, photo)
            delete_used(self)
        return member


# ---------------------------------------------------------------------------
# 3. Privacy Settings Form
# ---------------------------------------------------------------------------

class PrivacySettingsForm(SaveOwnFieldsMixin, forms.ModelForm):
    """
    Form for privacy and directory visibility preferences.

    The newsletter is not on the account: the view reads this box and changes the
    subscription of the address.
    """

    newsletter = forms.BooleanField(
        required=False,
        label=_("Subscribe to newsletter"),
        help_text=with_email_note(_(
            "The newsletter arrives at the address of your account. Untick the box to stop."
        )),
        # A page left open must not subscribe again who has left in the meantime.
        show_hidden_initial=True,
    )

    class Meta:
        model = get_user_model()
        fields = [
            "show_in_directory",
            "public_profile",
            "show_real_name_to_members",
        ]
        # Member-facing help, kept here so the model help can address staff.
        help_texts = {
            "show_in_directory": _(
                "When enabled, your display name, your photo, your city and the day you became "
                "a member appear in the member directory, visible to other members."
            ),
            "public_profile": _(
                "When enabled, your profile page is visible to anyone, including non-members: "
                "your display name, the photo that you added, your city and province, your bio, "
                "the day you became a member and whether your membership is active."
            ),
            "show_real_name_to_members": _(
                "When enabled, active members can see your real first and last name."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["show_in_directory"].label = _("Show me in the member directory")
        self.fields["public_profile"].label = _("Make my profile public")
        self.fields["show_real_name_to_members"].label = _(
            "Show my real name to other members"
        )
        self.initial["newsletter"] = is_subscribed(self.instance)
        if not self.instance.email:
            del self.fields["newsletter"]
        elif not has_verified_address(self.instance):
            self.fields["newsletter"].help_text = with_email_note(_(
                "Your address is not verified, so this box cannot show whether it is "
                "subscribed. If you tick it you get an email with a link: the newsletter "
                "arrives only after you follow it and confirm."
            ))
        _drop_fields_of_functions_off(self)
        _apply_wcag_attrs(self)


# ---------------------------------------------------------------------------
# 4. Notification Preferences Form
# ---------------------------------------------------------------------------

class NotificationPreferencesForm(SaveOwnFieldsMixin, forms.ModelForm):
    """Form for email/push notification toggles and digest frequency."""

    class Meta:
        model = get_user_model()
        fields = [
            "email_notifications",
            "push_notifications",
            "news_updates",
            "event_updates",
            "event_reminders",
            "membership_alerts",
            "partner_updates",
            "aid_requests",
            "partner_events",
            "partner_event_comments",
            "digest_frequency",
        ]
        # Member-facing help, kept here so the model help can address staff.
        help_texts = {
            "email_notifications": with_email_note(_("Receive notifications via email.")),
            "push_notifications": _(
                "Receive push notifications in your browser (requires PWA support)."
            ),
            "news_updates": _(
                "Get notified when new articles or announcements are published."
            ),
            "event_updates": _(
                "Get notified about new events and changes to events you registered "
                "for."
            ),
            "event_reminders": _(
                "Receive a reminder before events you are registered for."
            ),
            "membership_alerts": _(
                "Alerts about membership expiry, renewal, and card updates."
            ),
            "partner_updates": _("News and promotions from partner clubs."),
            "aid_requests": _("Notifications when someone nearby requests mutual aid."),
            "partner_events": _("Events published by federated partner clubs."),
            "partner_event_comments": _(
                "Comments on partner events you showed interest in."
            ),
            "digest_frequency": with_email_note(_(
                "How often to receive a digest email summarising your notifications. "
                "Emails about your own registrations and payments always leave at once."
            )),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email_notifications"].label = _("Email notifications")
        self.fields["push_notifications"].label = _("Push notifications")
        self.fields["news_updates"].label = _("News updates")
        self.fields["event_updates"].label = _("Event updates")
        self.fields["event_reminders"].label = _("Event reminders")
        self.fields["membership_alerts"].label = _("Membership alerts")
        self.fields["partner_updates"].label = _("Partner updates")
        self.fields["aid_requests"].label = _("Mutual aid requests")
        self.fields["partner_events"].label = _("Partner events")
        self.fields["partner_event_comments"].label = _("Partner event comments")
        self.fields["digest_frequency"].label = _("Digest frequency")
        if settings.DEMO_SITE:
            del self.fields["push_notifications"]
        _drop_fields_of_functions_off(self)
        _apply_wcag_attrs(self)


# ---------------------------------------------------------------------------
# 5. Aid Availability Form
# ---------------------------------------------------------------------------

class AidAvailabilityForm(SaveOwnFieldsMixin, forms.ModelForm):
    """Form for mutual-aid availability settings."""

    # ``accept_open_requests()`` writes them from the box ``aid_from_everybody``
    other_columns = ("aid_open_since", "aid_question_due")
    TOWN_IS_MISSING = _(
        "You offer help, so write your town in the City field: without it you are neither "
        "in the list of the helpers nor on the map."
    )

    aid_from_everybody = forms.BooleanField(
        required=False,
        label=_("I also accept requests from people who are not members"),
        help_text=format_lazy(
            "{} {}",
            with_email_note(_(
                "A stranger can then write to you with the open form of the site, without "
                "seeing your contacts. You get the request by email and decide whether to "
                "answer. If this is off, only members can ask you for help."
            )),
            # The same text is in templates/mutual_aid/includes/open_requests.html.
            _(
                "You also count, without your name, among the members who can help in your "
                "area. Visitors and partner clubs can read the name of a town if at least "
                "3 of you wrote it, and how many you are if you are at least 3."
            ),
        ),
    )

    class Meta:
        model = get_user_model()
        fields = [
            "aid_available",
            "aid_radius_km",
            "aid_location_city",
            "aid_coordinates",
            "aid_notes",
        ]
        widgets = {
            "aid_notes": forms.Textarea(attrs={"rows": 3}),
            "aid_coordinates": forms.HiddenInput(),
        }
        # Member-facing help, kept here so the model help can address staff.
        help_texts = {
            "aid_available": _(
                "Enable this to appear in the mutual aid helper directory."
            ),
            "aid_radius_km": _(
                "Maximum distance in km you are willing to travel to help. Example: "
                "25"
            ),
            "aid_location_city": _(
                "The city where you are usually based for mutual aid."
            ),
            "aid_coordinates": _(
                "Latitude and longitude, comma-separated. Example: 45.4642,9.1900"
            ),
            "aid_notes": _(
                "Additional information: tools, skills, vehicle type, availability "
                "hours."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["aid_available"].label = _("I am available for mutual aid")
        self.fields["aid_radius_km"].label = _("Radius (km)")
        self.fields["aid_location_city"].label = _("City")
        self.fields["aid_coordinates"].label = _("Coordinates (lat,lon)")
        self.fields["aid_notes"].label = _("Notes")
        self.initial["aid_from_everybody"] = bool(self.instance.aid_open_since)
        _apply_wcag_attrs(self)

    def clean_aid_coordinates(self):
        return clean_position(self, "aid_coordinates")

    def clean(self):
        cleaned = super().clean()
        town = cleaned.get("aid_location_city") or self.has_error("aid_location_city")
        if cleaned.get("aid_available") and not town:
            self.add_error("aid_location_city", self.TOWN_IS_MISSING)
        return cleaned

    def save(self, commit=True):
        self.instance.accept_open_requests(self.cleaned_data["aid_from_everybody"])
        return super().save(commit)
