"""
Custom user model for ClubCMS.

This module defines ClubUser which extends Django's AbstractUser.
AUTH_USER_MODEL = "members.ClubUser" is set in settings/base.py,
so this model MUST exist before any migrations can run.

Also defines MembersAreaPage — a RoutablePageMixin page that serves
all member-account views (profile, card, directory, etc.) as sub-routes.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.http import Http404
from django.utils.decorators import method_decorator
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from wagtail.admin.panels import FieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField
from wagtail.models import Page

from apps.core.mail import with_email_note
from apps.core.sections import OnePerLanguageMixin
from apps.website.functions import MUTUAL_AID, is_on

# How many days before the expiry a member can ask again for a plan. The first reminder
# leaves on that day.
RENEWAL_DAYS = 30


def email_languages():
    """A function, so that another language of the site needs no migration."""
    return settings.LANGUAGES


def new_profile_code():
    """64 random bits: short enough to share, too many to guess or walk through."""
    return secrets.token_hex(8)


class RandomProfileCode(models.Func):
    """
    ``new_profile_code()`` made by the database.

    It gives a code to the members already there when the column is added, and to
    those created by a process that does not know the column, as the previous
    release does between the migration and the restart. The first and the last
    eight digits of a version 4 UUID are all random.
    """

    template = "LEFT(GEN_RANDOM_UUID()::text, 8) || RIGHT(GEN_RANDOM_UUID()::text, 8)"
    output_field = models.CharField()

    def as_sqlite(self, compiler, connection, **extra_context):
        return self.as_sql(
            compiler,
            connection,
            template="LOWER(HEX(RANDOMBLOB(8)))",
            **extra_context,
        )


class ClubUser(AbstractUser):
    """
    Extended user model for motorcycle club members.

    Adds personal data, membership card fields, address, privacy
    preferences, and mutual aid availability on top of Django's
    built-in AbstractUser.
    """

    # Address of the public profile. Random, because the username would tell who
    # is behind a display name. Not editable, so no form can set it.
    profile_code = models.CharField(
        max_length=16,
        unique=True,
        editable=False,
        default=new_profile_code,
        db_default=RandomProfileCode(),
    )

    # ---- Display name system ----
    display_name = models.CharField(
        max_length=100, blank=True,
        verbose_name=_("Display name"),
        help_text=_(
            "Nickname shown on the site instead of the real name. "
            "If empty, the site shows the first name and last initial."
        ),
    )
    show_real_name_to_members = models.BooleanField(
        default=False,
        verbose_name=_("Show real name to members"),
        help_text=_(
            "If on, active members see the full name instead of the display name. "
            "Staff always see the full name."
        ),
    )

    # Set only by the sign-up: no form can change it. Empty for the members who were there
    # before the site asked, and for those added by staff.
    adult_declared_on = models.DateField(
        null=True, blank=True, editable=False,
        verbose_name=_("Declaration of age"),
        help_text=_(
            "People declare it when they sign up on the site. Members who signed up "
            "before the site asked, and those added by staff, have no declaration and "
            "are not blocked."
        ),
    )

    # ---- Personal data ----
    phone = models.CharField(
        max_length=30, blank=True,
        verbose_name=_("Phone"),
        help_text=_(
            "Landline with country prefix, for example +39 02 1234567. "
            "Partner clubs can use it to verify the membership card."
        ),
    )
    mobile = models.CharField(
        max_length=30, blank=True,
        verbose_name=_("Mobile phone"),
        help_text=_(
            "With country prefix, for example +39 333 1234567. Prefilled as the "
            "contact number when the member asks for mutual aid."
        ),
    )
    photo = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Photo"),
        help_text=_("Shown next to the member's name in the member directory."),
    )

    # ---- Address ----
    address = models.CharField(
        max_length=255, blank=True,
        verbose_name=_("Address"),
        help_text=_("Street and house number. Example: Via Roma 42"),
    )
    city = models.CharField(
        max_length=100, blank=True,
        verbose_name=_("City"),
        help_text=_(
            "Shown in the member directory and on the public profile. "
            "Partner clubs can use it to verify the membership card."
        ),
    )
    province = models.CharField(
        max_length=2, blank=True,
        verbose_name=_("Province"),
        help_text=_(
            "Two-letter code, shown after the city on the public profile. "
            "Example: MI"
        ),
    )
    postal_code = models.CharField(
        max_length=5, blank=True,
        verbose_name=_("Postal code"),
    )
    country = models.CharField(
        max_length=2, default="IT",
        verbose_name=_("Country"),
        help_text=_(
            "Two-letter ISO 3166-1 code, for example IT for Italy "
            "or CH for Switzerland."
        ),
    )

    # ---- Membership card ----
    card_number = models.CharField(max_length=50, blank=True, unique=True, null=True,
        verbose_name=_("Card number"),
    )
    membership_date = models.DateField(null=True, blank=True,
        verbose_name=_("Member since"),
    )
    membership_expiry = models.DateField(null=True, blank=True,
        verbose_name=_("Membership expiry"),
    )

    CARD_STATUS_CHOICES = [
        ("active", _("Active")),
        ("suspended", _("Suspended")),
        ("terminated", _("Terminated")),
    ]
    card_status = models.CharField(
        max_length=20,
        choices=CARD_STATUS_CHOICES,
        default="active",
        verbose_name=_("Card status"),
    )
    card_status_reason = models.TextField(
        blank=True,
        verbose_name=_("Card status reason"),
    )
    card_status_changed = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Card status changed at"),
    )
    # Written only by apps/members/retention.py.
    delete_on = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Data deleted on"),
        help_text=_(
            "On this day the site deletes the account and the data, because the "
            "membership ended long ago or never started. To avoid it, renew the "
            "membership or issue a card."
        ),
    )
    delete_email_sent_on = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Email about the deletion sent on"),
        help_text=_(
            "The site deletes nothing before 30 days have passed since this email. "
            "If the person has no email address, the days count from the notice on "
            "the home page of the admin."
        ),
    )

    # ---- Preferences ----
    show_in_directory = models.BooleanField(
        default=False,
        verbose_name=_("Show in member directory"),
        help_text=_(
            "If on, the member appears in the member directory, "
            "which only active members and staff can see."
        ),
    )
    public_profile = models.BooleanField(
        default=False,
        verbose_name=_("Public profile"),
        help_text=_(
            "If on, anyone can open the member's profile page without logging in. "
            "It shows the display name, city, bio and member since date."
        ),
    )
    bio = models.TextField(
        blank=True,
        verbose_name=_("Bio"),
        help_text=_("Shown on the member's profile page when Public profile is on."),
    )

    # ---- Mutual aid ----
    aid_available = models.BooleanField(
        default=False,
        verbose_name=_("Available for mutual aid"),
        help_text=_(
            "If on, the member is listed as a helper in the mutual aid "
            "directory and map."
        ),
    )
    aid_radius_km = models.PositiveIntegerField(
        default=25,
        verbose_name=_("Mutual aid radius (km)"),
        help_text=_(
            "How far the member is willing to travel. Shown on their helper card."
        ),
    )
    aid_location_city = models.CharField(
        max_length=100, blank=True,
        verbose_name=_("Mutual aid city"),
        help_text=_(
            "Shown on the helper card. Helpers without a city do not appear "
            "on the mutual aid map."
        ),
    )
    aid_coordinates = models.CharField(
        max_length=50, blank=True,
        verbose_name=_("Mutual aid coordinates"),
        help_text=_(
            "Latitude and longitude, filled by the location picker on the member's "
            "mutual aid page and used for distance search. Example: 45.4642,9.1900"
        ),
    )
    aid_notes = models.TextField(
        blank=True,
        verbose_name=_("Mutual aid notes"),
        help_text=_(
            "Tools, skills, vehicle or hours. Shown on the helper card only if the "
            "member turns on \"Show helper notes\" in their mutual aid privacy settings."
        ),
    )
    # The day proves the consent. Only the member gives it: not editable, so the staff
    # cannot do it in their place.
    aid_open_since = models.DateField(
        null=True, blank=True, editable=False,
        verbose_name=_("Requests from people who are not members"),
        help_text=_(
            "Only the member can accept them, in their roadside assistance page. "
            "Until then only members can ask them for help."
        ),
    )
    # The email with that question, see apps/mutual_aid/question.py. Only for who offered
    # help before the question was there, until they answer or the email leaves.
    aid_question_due = models.BooleanField(default=False, db_default=False, editable=False)
    aid_question_sent_on = models.DateField(
        null=True, blank=True, editable=False,
        verbose_name=_("Email about people who are not members sent on"),
        help_text=_(
            "The site writes only once to who offered help before it had this "
            "question. No answer means no."
        ),
    )

    # Part of the secret address of the personal calendar, see apps/events/views.py: with
    # another number the earlier addresses stop working.
    calendar_version = models.PositiveIntegerField(default=0, db_default=0, editable=False)

    # ---- Notification preferences ----
    email_notifications = models.BooleanField(
        default=True,
        verbose_name=_("Email notifications"),
        help_text=_(
            "Master switch for email. If off, the member gets no notification "
            "emails, whatever the topic settings say."
        ),
    )
    push_notifications = models.BooleanField(
        default=False,
        verbose_name=_("Push notifications"),
        help_text=_(
            "Master switch for browser push notifications. If off, no push "
            "notifications are sent to the member."
        ),
    )
    news_updates = models.BooleanField(
        default=True,
        verbose_name=_("News updates"),
        help_text=_(
            "Notifies the member when a news article is published on the site."
        ),
    )
    event_updates = models.BooleanField(
        default=True,
        verbose_name=_("Event updates"),
        help_text=_(
            "Covers the member's own event registrations: confirmation, payment "
            "instructions, payment expiry and waitlist promotion."
        ),
    )
    event_reminders = models.BooleanField(
        default=True,
        verbose_name=_("Event reminders"),
    )
    membership_alerts = models.BooleanField(
        default=True,
        verbose_name=_("Membership alerts"),
        help_text=_("Reminders sent 30 days and 7 days before the membership expires."),
    )
    partner_updates = models.BooleanField(
        default=False,
        verbose_name=_("Partner updates"),
    )
    aid_requests = models.BooleanField(
        default=True,
        verbose_name=_("Mutual aid requests"),
        help_text=_("Notifies the member when someone asks them for mutual aid."),
    )
    partner_events = models.BooleanField(
        default=True,
        verbose_name=_("Partner events"),
    )
    partner_event_comments = models.BooleanField(
        default=True,
        verbose_name=_("Partner event comments"),
        help_text=_(
            "Notifies the member when someone else comments on a partner event "
            "they have commented on."
        ),
    )

    DIGEST_FREQUENCY_CHOICES = [
        ("immediate", _("Immediate")),
        ("daily", _("Daily")),
        ("weekly", _("Weekly")),
    ]
    digest_frequency = models.CharField(
        max_length=10, choices=DIGEST_FREQUENCY_CHOICES, default="daily",
        verbose_name=_("Digest frequency"),
        help_text=_(
            "Daily sends one summary at 07:00 the next day, weekly on Monday at "
            "07:00. Immediate sends each notification right away."
        ),
    )
    email_language = models.CharField(
        max_length=10, choices=email_languages, blank=True, default="", db_default="",
        verbose_name=_("Language of the emails"),
        help_text=_(
            "The member chooses it in the profile. Empty: the language that the person "
            "has in the admin, or the usual one of the club."
        ),
    )

    # ---- Products (composable membership) ----
    products = models.ManyToManyField(
        "website.Product",
        blank=True,
        related_name="members",
        verbose_name=_("Products"),
        help_text=_(
            "Products grant uploads, event registration and discounts. "
            "A member with no products has no restrictions and no discount."
        ),
    )

    class Meta:
        verbose_name = _("Club User")
        verbose_name_plural = _("Club Users")
        permissions = [("export_clubuser", "Can export the list of members")]

    def __str__(self):
        return self.get_visible_name()

    def clean_fields(self, exclude=None):
        """
        A number of the book of the money stays of who had it: the accountant finds the
        person by it. Here and not in ``clean``, so that a form without the number never
        meets the rule.
        """
        from apps.events.models import MoneyMovement

        super().clean_fields(exclude=exclude)
        if not self.card_number or "card_number" in (exclude or ()):
            return
        if ClubUser.objects.filter(pk=self.pk, card_number=self.card_number).exists():
            return
        of_others = MoneyMovement.objects.filter(member_number=self.card_number)
        if self.pk:
            of_others = of_others.exclude(registration__user=self.pk)
        if of_others.exists():
            raise ValidationError({
                "card_number": _(
                    "This number was already used: it is in the book of the money. Write another one."
                )
            })

    def get_display_name(self):
        """Return display_name if set, otherwise first_name or username."""
        if self.display_name:
            return self.display_name
        if self.first_name:
            return self.first_name
        return self.username

    def get_visible_name(self, viewer=None):
        """
        Return the appropriate display name based on who is viewing.

        Never empty: without any name it is a neutral label, not the username.
        """
        full_name = self.get_full_name()

        if full_name and viewer and getattr(viewer, "is_staff", False):
            return f"{full_name} ({self.display_name})" if self.display_name else full_name

        if (
            full_name
            and viewer
            and getattr(viewer, "is_active_member", False)
            and self.show_real_name_to_members
        ):
            return full_name

        if self.display_name:
            return self.display_name

        last_initial = f"{self.last_name[0]}." if self.last_name else ""
        return f"{self.first_name} {last_initial}".strip() or str(_("Member"))

    @property
    def membership_problem(self):
        """
        Why this is not an active member: "suspended", "terminated", "none" or "expired".
        Empty for an active member.

        The state of the card comes first: a renewal does not end a suspension.
        """
        from django.utils import timezone

        if self.card_status != "active":
            return self.card_status
        if not self.membership_expiry:
            return "none"
        return "expired" if self.membership_expiry < timezone.localdate() else ""

    @property
    def is_active_member(self):
        return not self.membership_problem

    @property
    def can_see_directory(self):
        return self.is_active_member or self.is_staff

    @property
    def own_photo(self):
        """The photo, if the member added it. None for one that staff chose."""
        photo = self.photo
        return photo if photo and photo.uploaded_by_user_id == self.pk else None

    @property
    def has_aid_data(self):
        """The member said something about roadside help, which can be read and deleted."""
        return bool(
            self.aid_available
            or self.aid_radius_km != self._meta.get_field("aid_radius_km").default
            or self.aid_location_city
            or self.aid_coordinates
            or self.aid_notes
            or self.aid_open_since
            or self.aid_contact_choices
        )

    @property
    def aid_contact_choices(self):
        """What the member lets the others see: the labels of the choices that are on."""
        from apps.mutual_aid.models import AidPrivacySettings

        choices = AidPrivacySettings.objects.filter(user=self).first()
        return choices.labels_on if choices else []

    def accept_open_requests(self, accepted):
        """Requests from people who are not members. The caller saves."""
        from django.utils import timezone

        self.aid_question_due = False  # a no is an answer too
        if accepted != bool(self.aid_open_since):
            self.aid_open_since = timezone.localdate() if accepted else None

    def get_aid_open_since_display(self):
        if not self.aid_open_since:
            return _("Not accepted")
        return _("Accepted: %(day)s") % {"day": date_format(self.aid_open_since)}

    def clear_aid_data(self):
        from apps.mutual_aid.models import AidPrivacySettings

        AidPrivacySettings.objects.filter(user=self).delete()
        names = (
            "aid_available", "aid_radius_km", "aid_location_city", "aid_coordinates",
            "aid_notes", "aid_open_since", "aid_question_due", "aid_question_sent_on",
        )  # fmt: skip
        for name in names:
            setattr(self, name, self._meta.get_field(name).get_default())
        self.save(update_fields=names)

    @property
    def is_expired(self):
        return not self.is_active_member

    @property
    def days_to_expiry(self):
        from django.utils import timezone

        if not self.membership_expiry:
            return None
        return (self.membership_expiry - timezone.localdate()).days

    def get_adult_declared_on_display(self):
        if not self.adult_declared_on:
            return _("No declaration")
        return _("At least 18 years old. Declared: %(day)s") % {
            "day": date_format(self.adult_declared_on)
        }

    @property
    def renewal_opens_on(self):
        """The first day to ask again for a plan that the member has. None without an expiry."""
        return self.membership_expiry and self.membership_expiry - timedelta(days=RENEWAL_DAYS)

    @property
    def is_renewal_open(self):
        from django.utils import timezone

        opens_on = self.renewal_opens_on
        return bool(opens_on) and opens_on <= timezone.localdate()

    def with_request_state(self, products):
        """
        The products as a list, each with ``request_state``: what happens to a request for
        it now. The site takes it when the word is "new" or "renewal", and refuses it when
        it is "pending" or "held". The pages show the button with the same word.

        A plan is the same one in every language.
        """
        held = set(self.held_products.values_list("translation_key", flat=True))
        pending = set(
            self.membership_requests.filter(status="pending").values_list(
                "product__translation_key", flat=True
            )
        )
        products = list(products)
        for product in products:
            if product.translation_key in pending:
                product.request_state = "pending"
            elif product.translation_key not in held:
                product.request_state = "new"
            else:
                product.request_state = "renewal" if self.is_renewal_open else "held"
        return products

    def ask_for(self, product, notes=""):
        """Send the request, if the site takes it now. Return the ``request_state``."""
        with transaction.atomic():
            # Two clicks, or an approval at the same moment, come one after the other.
            member = ClubUser.objects.select_for_update().get(pk=self.pk)
            state = member.with_request_state([product])[0].request_state
            if state in ("new", "renewal"):
                MembershipRequest.objects.create(user=member, product=product, notes=notes)
        return state

    @property
    def card_as_shown(self):
        """
        What "Renew" and "Issue" change. The page sends it back with the button: when it is
        no longer the same, the button was pressed twice or somebody else came first.
        """
        return f"{self.card_number or ''} {self.membership_expiry or ''}"

    @property
    def request_before_renewal(self):
        """
        The pending request that staff must decide before they renew or issue the card by
        hand: its approval adds a period of its own. Any plan counts, because the period
        given by hand belongs to none.
        """
        return self.membership_requests.filter(status="pending").first()

    @property
    def held_products(self):
        """
        The products that the member has now. After the expiry date, or with a terminated
        card, there are none. Not ``is_active_member``: a suspended member still has them,
        and so does who has no expiry date.
        """
        from django.utils import timezone

        is_past = self.membership_expiry and self.membership_expiry < timezone.localdate()
        if self.card_status == "terminated" or is_past:
            return self.products.none()
        return self.products.all()

    @property
    def can_upload(self):
        if not self.products.exists():
            return True
        return self.products.filter(grants_upload=True).exists()

    @property
    def can_register_events(self):
        # If the user has no products assigned, no restriction applies.
        if not self.products.exists():
            return True
        return self.products.filter(grants_events=True).exists()

    @property
    def max_discount_percent(self):
        result = self.products.filter(grants_discount=True).aggregate(
            max_discount=models.Max("discount_percent")
        )
        return result["max_discount"] or 0

    def issue_card(self, validity_days=365, force_new=False):
        """
        Issue a new membership card to the user.
        
        Generates card_number if not present, sets membership_date to today,
        and counts the validity from today.
        
        Args:
            validity_days: Length of the membership, see ``new_expiry()``.
            force_new: If True, issues a new card number even if one exists
                       (used when re-issuing after termination).
        
        Returns True if card was issued, False if user already has an active card.
        """
        from django.utils import timezone

        from apps.members.utils import generate_card_number, new_expiry

        # Don't re-issue if already has active card (unless forcing)
        if self.card_number and self.card_status == "active" and self.is_active_member and not force_new:
            return False

        # Generate new card number if needed or forcing new card
        if not self.card_number or force_new:
            self.card_number = generate_card_number()

        # Set membership dates
        today = timezone.localdate()
        if not self.membership_date or force_new:
            self.membership_date = today
        
        self.membership_expiry = new_expiry(validity_days)
        
        # Reset card status to active
        self.card_status = "active"
        self.card_status_reason = ""
        self.card_status_changed = timezone.now()
        
        self.save()
        return True

    def renew_card(self, validity_days=365):
        """
        Renew an existing membership card.
        
        Extends expiry from current expiry date (if in future) or from today.
        Returns True if renewed, False if no card exists.
        """
        from apps.members.utils import new_expiry

        if not self.card_number:
            return False

        self.membership_expiry = new_expiry(validity_days, self.membership_expiry)
        self.save()
        return True


class CardNumberSequence(models.Model):
    """The last card number given for a prefix and a year."""

    prefix = models.CharField(max_length=10, blank=True, editable=False)
    year = models.PositiveIntegerField(editable=False)
    last_number = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["prefix", "year"], name="unique_card_number_sequence"
            ),
        ]

    def __str__(self):
        return f"{self.prefix} {self.year}: {self.last_number}"


# ---------------------------------------------------------------------------
# MembershipRequest — Request to purchase a membership product
# ---------------------------------------------------------------------------


class MembershipRequest(models.Model):
    """
    Tracks membership purchase requests from users.

    Flow:
    1. User selects a product and submits a request
    2. Admin reviews and approves/rejects
    3. If approved, the product is assigned and card generated
    """

    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
        ("cancelled", _("Cancelled")),
    ]

    # Empty in the approved requests of who was deleted: the accounts need the rest.
    user = models.ForeignKey(
        ClubUser,
        on_delete=models.CASCADE,
        null=True,
        related_name="membership_requests",
        verbose_name=_("User"),
    )
    product = models.ForeignKey(
        "website.Product",
        on_delete=models.CASCADE,
        related_name="membership_requests",
        verbose_name=_("Product"),
        help_text=_(
            "Approving the request adds this product to the member and extends "
            "the membership by the product's validity days."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
        verbose_name=_("Status"),
    )
    notes = models.TextField(
        blank=True,
        verbose_name=_("Notes"),
        help_text=_("Written by the member when sending the request."),
    )
    admin_notes = models.TextField(
        blank=True,
        verbose_name=_("Response to the member"),
        help_text=_(
            "Shown on the member's request page. A reason entered when rejecting "
            "the request replaces this text."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Updated"))
    processed_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name=_("Processed at"),
    )
    processed_by = models.ForeignKey(
        ClubUser,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="processed_requests",
        verbose_name=_("Processed by"),
    )

    class Meta:
        verbose_name = _("Membership Request")
        verbose_name_plural = _("Membership Requests")
        ordering = ["-created_at"]

    def __str__(self):
        name = self.user.username if self.user else _("Former member")
        return f"{name} - {self.product.name} ({self.get_status_display()})"

    @property
    def reason_to_decide_first(self):
        """Why staff find no renewal by hand, see ``ClubUser.request_before_renewal``."""
        return _(
            "This member has a pending request for %(plan)s. Approve or reject it first: the "
            "approval extends the membership, and a renewal from here would be added to it."
        ) % {"plan": self.product.name}

    def _lock_if_pending(self):
        """
        Lock the row until the end of the transaction and read it again.

        Two people can decide at the same moment: the second one waits here,
        then finds the request already decided.
        """
        self.refresh_from_db(
            from_queryset=type(self).objects.select_for_update()
        )
        return self.status == "pending"

    @transaction.atomic
    def approve(self, admin_user=None):
        """
        Approve the request and assign the product to the user.
        Also generates a card number if the user doesn't have one, or if staff closed the
        card. A suspended card stays suspended: only staff open it again.
        """
        from django.utils import timezone

        from apps.members.utils import generate_card_number, new_expiry

        if not self._lock_if_pending():
            return False

        # Another request of the same member may be changing the expiry
        self.user = ClubUser.objects.select_for_update().get(pk=self.user_id)

        # Assign product to user
        self.user.products.add(self.product)

        validity_days = getattr(self.product, 'validity_days', 365)
        if self.user.card_status == "terminated":
            # The closed membership does not go on: a new card, without the days left there.
            self.user.issue_card(validity_days, force_new=True)
        else:
            # Generate card number if needed
            if not self.user.card_number:
                self.user.card_number = generate_card_number()

            # Set membership dates if not set
            if not self.user.membership_date:
                self.user.membership_date = timezone.localdate()

            self.user.membership_expiry = new_expiry(validity_days, self.user.membership_expiry)

            self.user.save()

        # Update request status
        self.status = "approved"
        self.processed_at = timezone.now()
        self.processed_by = admin_user
        self.save()

        return True

    @transaction.atomic
    def reject(self, admin_user=None, reason=""):
        """Reject the membership request."""
        from django.utils import timezone

        if not self._lock_if_pending():
            return False

        self.status = "rejected"
        self.processed_at = timezone.now()
        self.processed_by = admin_user
        if reason:
            self.admin_notes = reason
        self.save()

        return True

    @transaction.atomic
    def cancel(self):
        """The member takes the request back, unless staff decided it first."""
        if not self._lock_if_pending():
            return False
        self.status = "cancelled"
        self.save(update_fields=["status", "updated_at"])
        return True


class DeletionRequest(models.Model):
    """
    A member asked for the deletion of their account: see deletion.py.

    The row goes with the account, or when the member takes the request back.
    """

    user = models.OneToOneField(
        ClubUser,
        on_delete=models.CASCADE,
        related_name="deletion_request",
        verbose_name=_("User"),
    )
    asked_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Asked on"))

    class Meta:
        verbose_name = _("deletion request")
        verbose_name_plural = _("deletion requests")
        ordering = ["asked_at"]
        # Nobody writes or changes one in the admin: who can delete a member confirms it.
        default_permissions = ()

    def __str__(self):
        """Without the name: the logs keep the title after the deletion."""
        return f"{self._meta.verbose_name} {self.pk}"


# ═══════════════════════════════════════════════════════════════════════════
# MembersAreaPage — RoutablePageMixin page for all account views
# ═══════════════════════════════════════════════════════════════════════════


class MembersAreaPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Container page for all member-account views.

    Routes:
        /                       — landing (card overview if logged in)
        /profile/               — edit profile (login required)
        /profile/calendar/      — new address of the personal calendar (login required)
        /card/                  — digital membership card (login required)
        /privacy/               — privacy settings (login required)
        /data/                  — what the site holds about the member (login and password)
        /data/download/         — the file with it (login and password, POST)
        /data/deletion/         — ask for the deletion of the account (the same)
        /data/deletion/withdraw/ — take that request back (login required, POST)
        /notifications/         — notification preferences (login required)
        /aid/                   — mutual-aid availability (login required)
        /directory/             — member directory (active members and staff)
        /membership-request/<id>/ — request a product (login required)
        /membership-requests/   — user's request history (login required)
        /<profile_code>/        — public profile (public)
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown at the top of the members area landing page."),
    )
    directory_intro = RichTextField(
        blank=True,
        verbose_name=_("Directory introduction"),
    )
    card_help_text = RichTextField(
        blank=True,
        verbose_name=_("Card help text"),
    )

    parent_page_types = ["wagtailcore.Page", "website.HomePage"]
    subpage_types = []
    template = "members/pages/members_area_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("directory_intro"),
        FieldPanel("card_help_text"),
    ]

    class Meta:
        verbose_name = _("Members Area Page")
        verbose_name_plural = _("Members Area Pages")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _login_required(self, request):
        """Return a redirect to login if user is not authenticated, else None."""
        if not request.user.is_authenticated:
            from django.conf import settings as django_settings
            from django.shortcuts import redirect

            login_url = getattr(django_settings, "LOGIN_URL", "/account/login/")
            return redirect(f"{login_url}?next={request.path}")
        return None

    # ------------------------------------------------------------------
    # Landing
    # ------------------------------------------------------------------

    @route(r"^$")
    def landing_view(self, request):
        if request.user.is_authenticated:
            from django.shortcuts import redirect

            return redirect(self.url + self.reverse_subpage("card"))
        return self.render(request)

    # ------------------------------------------------------------------
    # Profile
    # ------------------------------------------------------------------

    @route(r"^profile/$", name="profile")
    def profile_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.contrib import messages

        from apps.members.forms import ProfileForm

        user = request.user
        if request.method == "POST":
            form = ProfileForm(request.POST, request.FILES, instance=user)
            if form.is_valid():
                form.save()
                messages.success(request, _("Profile updated successfully."))
                from django.shortcuts import redirect

                return redirect(self.url + self.reverse_subpage("profile"))
        else:
            form = ProfileForm(instance=user)

        from apps.events.views import my_events_address

        return self.render(
            request,
            template="account/profile.html",
            context_overrides={
                "form": form,
                "page": self,
                "calendar_address": my_events_address(request),
                "deletion_request": DeletionRequest.objects.filter(user=user).first(),
            },
        )

    @route(r"^profile/calendar/$", name="new_calendar_address")
    def new_calendar_address_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.contrib import messages
        from django.shortcuts import redirect

        if request.method == "POST":
            ClubUser.objects.filter(pk=request.user.pk).update(
                calendar_version=models.F("calendar_version") + 1
            )
            messages.success(
                request,
                _(
                    "Your calendar has a new address. The earlier address does not work any "
                    "more: put the new one in your calendar app."
                ),
            )
        return redirect(self.url + self.reverse_subpage("profile") + "#calendar")

    # ------------------------------------------------------------------
    # Card
    # ------------------------------------------------------------------

    @route(r"^card/$", name="card")
    def card_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from apps.members.card.content import card_validity, club_address, qr_text
        from apps.members.utils import card_name, has_barcode
        from apps.website.models.settings import SiteSettings

        user = request.user
        club = SiteSettings.for_request(request)
        # Everything that the PDF says: this page is its accessible alternative.
        ctx = {
            "user": user,
            "card_name": card_name(user),
            "validity": card_validity(user),
            "qr_text": qr_text(user),
            "has_barcode": has_barcode(user),
            "club": club,
            "club_name": club.resolved_site_name,
            "club_address": club_address(club),
            "page": self,
        }

        # User's products: in the language of the page, each one once
        ctx["user_products"] = list(dict.fromkeys(p.localized for p in user.held_products))

        # Available products for purchase
        from apps.website.models.snippets import Product
        from wagtail.models import Locale

        locale = Locale.get_active()
        ctx["available_products"] = user.with_request_state(
            Product.objects.filter(is_active=True, locale=locale).order_by("order")
        )

        # Membership request status for banner
        from django.utils import timezone

        ctx["pending_requests"] = MembershipRequest.objects.filter(
            user=user, status="pending"
        ).select_related("product")
        thirty_days_ago = timezone.now() - timedelta(days=30)
        ctx["recent_resolved"] = (
            MembershipRequest.objects.filter(
                user=user,
                status__in=["approved", "rejected"],
                processed_at__gte=thirty_days_ago,
            )
            .select_related("product")
            .order_by("-processed_at")[:3]
        )

        return self.render(
            request,
            template="account/card.html",
            context_overrides=ctx,
        )

    # ------------------------------------------------------------------
    # Privacy
    # ------------------------------------------------------------------

    @route(r"^privacy/$", name="privacy")
    def privacy_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.contrib import messages

        from apps.members.forms import PrivacySettingsForm

        user = request.user
        if request.method == "POST":
            form = PrivacySettingsForm(request.POST, instance=user)
            if form.is_valid():
                form.save()
                messages.success(request, _("Privacy settings saved."))
                if "newsletter" in form.changed_data:
                    self._change_newsletter(request, form.cleaned_data["newsletter"])
                from django.shortcuts import redirect

                return redirect(self.url + self.reverse_subpage("privacy"))
        else:
            form = PrivacySettingsForm(instance=user)

        return self.render(
            request,
            template="account/privacy.html",
            context_overrides={"form": form, "page": self},
        )

    @staticmethod
    def _change_newsletter(request, wanted):
        from django.contrib import messages

        from apps.website import services_subscription as newsletter

        if not wanted:
            newsletter.unsubscribe_account(request.user)
        elif not newsletter.subscribe_account(request, request.user):
            messages.error(request, newsletter.not_sent())
        elif not newsletter.is_subscribed(request.user):
            messages.info(request, newsletter.next_step())

    # ------------------------------------------------------------------
    # The data of the member
    # ------------------------------------------------------------------

    @route(r"^data/$", name="my_data")
    def my_data_view(self, request):
        from apps.members import views_data

        return views_data.my_data(self, request)

    @route(r"^data/download/$", name="download_data")
    def download_data_view(self, request):
        from apps.members import views_data

        return views_data.download_data(self, request)

    @route(r"^data/deletion/$", name="ask_deletion")
    def ask_deletion_view(self, request):
        from apps.members import views_data

        return views_data.ask_deletion(self, request)

    @route(r"^data/deletion/withdraw/$", name="withdraw_deletion")
    def withdraw_deletion_view(self, request):
        from apps.members import views_data

        return views_data.withdraw_deletion(self, request)

    # ------------------------------------------------------------------
    # Notification preferences
    # ------------------------------------------------------------------

    @route(r"^notifications/preferences/$", name="notification_prefs")
    def notification_prefs_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.conf import settings as django_settings
        from django.contrib import messages

        from apps.members.forms import NotificationPreferencesForm

        user = request.user
        if request.method == "POST":
            form = NotificationPreferencesForm(request.POST, instance=user)
            if form.is_valid():
                form.save()
                messages.success(request, _("Notification preferences saved."))
                from django.shortcuts import redirect

                return redirect(
                    self.url + self.reverse_subpage("notification_prefs")
                )
        else:
            form = NotificationPreferencesForm(instance=user)

        vapid = getattr(django_settings, "WEBPUSH_SETTINGS", {})
        return self.render(
            request,
            template="account/notifications.html",
            context_overrides={
                "form": form,
                "page": self,
                "push_is_off": django_settings.DEMO_SITE,
                "vapid_public_key": vapid.get("VAPID_PUBLIC_KEY", ""),
                "push_devices": list(
                    user.push_subscriptions.filter(is_active=True).values_list(
                        "endpoint", flat=True
                    )
                ),
            },
        )

    # ------------------------------------------------------------------
    # Mutual-aid availability
    # ------------------------------------------------------------------

    @route(r"^aid/$", name="aid")
    def aid_view(self, request):
        is_open = is_on(MUTUAL_AID, request)
        # While roadside help is off, who saved something can still read and delete it.
        if not is_open and not getattr(request.user, "has_aid_data", False):
            raise Http404
        redir = self._login_required(request)
        if redir:
            return redir

        from django.contrib import messages

        from apps.members.forms import AidAvailabilityForm

        user = request.user
        if not is_open:
            if request.method == "POST":
                from django.shortcuts import redirect

                user.clear_aid_data()
                messages.success(
                    request, _("Your roadside assistance details were deleted.")
                )
                return redirect(self.url)
            return self.render(
                request, template="account/aid_off.html", context_overrides={"page": self}
            )

        from apps.mutual_aid.forms import AidPrivacyForm
        from apps.mutual_aid.models import AidPrivacySettings

        data = request.POST if request.method == "POST" else None
        form = AidAvailabilityForm(data, instance=user)
        # Always the row of who is logged in: nothing in the request chooses it
        choices, _created = AidPrivacySettings.objects.get_or_create(user=user)
        contacts = AidPrivacyForm(data, instance=choices)
        if all([form.is_valid(), contacts.is_valid()]):
            with transaction.atomic():
                form.save()
                contacts.save()
            messages.success(request, _("Mutual aid availability saved."))
            from django.shortcuts import redirect

            return redirect(self.url + self.reverse_subpage("aid"))

        ctx = {"form": form, "contacts": contacts, "page": self}
        coords = user.aid_coordinates
        if coords and "," in coords:
            parts = coords.split(",", 1)
            try:
                ctx["initial_lat"] = float(parts[0].strip())
                ctx["initial_lng"] = float(parts[1].strip())
            except (ValueError, IndexError):
                pass

        return self.render(
            request,
            template="account/aid.html",
            context_overrides=ctx,
        )

    # ------------------------------------------------------------------
    # Member directory
    # ------------------------------------------------------------------

    @route(r"^directory/$", name="directory")
    def directory_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        if not request.user.can_see_directory:
            response = self.render(request, template="account/directory_closed.html")
            response.status_code = 403
            return response

        from django.core.paginator import Paginator
        from django.utils import timezone

        # The same rule as `is_active_member`: who renews is listed again.
        qs = ClubUser.objects.filter(
            show_in_directory=True,
            is_active=True,
            card_status="active",
            membership_expiry__gte=timezone.localdate(),
        ).order_by("last_name", "first_name")

        paginator = Paginator(qs, 30)
        page_number = request.GET.get("page")
        page_obj = paginator.get_page(page_number)

        viewer = request.user
        for member in page_obj:
            member.visible_name = member.get_visible_name(viewer=viewer)

        return self.render(
            request,
            template="account/directory.html",
            context_overrides={
                "members": page_obj,
                "page_obj": page_obj,
                "is_paginated": page_obj.has_other_pages(),
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Membership request (create)
    # ------------------------------------------------------------------

    @route(r"^membership-request/(?P<product_id>\d+)/$", name="membership_request")
    def membership_request_view(self, request, product_id):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.contrib import messages
        from django.http import Http404
        from django.shortcuts import redirect

        from apps.website.models.snippets import Product

        product_id = int(product_id)
        try:
            product = Product.objects.get(pk=product_id, is_active=True)
        except Product.DoesNotExist:
            raise Http404(_("Product not found."))

        user = request.user
        card_url = self.url + self.reverse_subpage("card")

        if request.method == "POST":
            state = user.ask_for(product, request.POST.get("notes", "").strip())
        else:
            state = user.with_request_state([product])[0].request_state

        if state == "held":
            refusal = _("You already have this membership.")
            if user.renewal_opens_on:
                opens = _("You can renew this membership from %(day)s.") % {
                    "day": date_format(user.renewal_opens_on)
                }
                refusal = f"{refusal} {opens}"
            messages.info(request, refusal)
            return redirect(card_url)

        if state == "pending":
            messages.info(
                request,
                _("You already have a pending request for this product."),
            )
            return redirect(card_url)

        if request.method == "POST":
            messages.success(
                request,
                with_email_note(_(
                    "Your membership request has been submitted! "
                    "The club will contact you shortly."
                )),
            )
            return redirect(card_url)

        return self.render(
            request,
            template="account/membership_request.html",
            context_overrides={
                "product": product,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Membership requests (list)
    # ------------------------------------------------------------------

    @route(r"^membership-requests/$", name="membership_requests")
    def membership_requests_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        requests_qs = MembershipRequest.objects.filter(
            user=request.user
        ).order_by("-created_at")

        active = [r for r in requests_qs if r.status == "pending"]
        archived = [r for r in requests_qs if r.status != "pending"]

        return self.render(
            request,
            template="account/membership_requests.html",
            context_overrides={
                "requests": requests_qs,
                "active_requests": active,
                "archived_requests": archived,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Membership request detail (single)
    # ------------------------------------------------------------------

    @route(r"^request/(?P<pk>\d+)/$", name="request_detail")
    def request_detail_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.http import Http404

        try:
            membership_req = MembershipRequest.objects.select_related(
                "product"
            ).get(pk=pk, user=request.user)
        except MembershipRequest.DoesNotExist:
            raise Http404

        # Build stepper steps
        steps = [
            {
                "label": _("Submitted"),
                "date": membership_req.created_at,
                "done": True,
            },
            {
                "label": _("Under Review"),
                "date": None,
                "done": membership_req.status != "pending",
            },
        ]
        if membership_req.status == "approved":
            steps.append(
                {
                    "label": _("Approved"),
                    "date": membership_req.processed_at,
                    "done": True,
                }
            )
        elif membership_req.status == "rejected":
            steps.append(
                {
                    "label": _("Rejected"),
                    "date": membership_req.processed_at,
                    "done": True,
                }
            )
        elif membership_req.status == "cancelled":
            steps.append(
                {
                    "label": _("Cancelled"),
                    "date": membership_req.updated_at,
                    "done": True,
                }
            )
        else:
            steps.append(
                {
                    "label": _("Decision"),
                    "date": None,
                    "done": False,
                }
            )

        # The first step that is not done is where the request is now.
        current = next((step for step in steps if not step["done"]), None)

        return self.render(
            request,
            template="account/request_detail.html",
            context_overrides={
                "membership_req": membership_req,
                "steps": steps,
                "current_step": current,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Cancel membership request
    # ------------------------------------------------------------------

    @route(r"^request/(?P<pk>\d+)/cancel/$", name="cancel_request")
    def cancel_request_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.http import Http404
        from django.shortcuts import redirect
        from django.views.decorators.http import require_POST

        if request.method != "POST":
            raise Http404

        try:
            membership_req = MembershipRequest.objects.get(pk=pk, user=request.user)
        except MembershipRequest.DoesNotExist:
            raise Http404

        from django.contrib import messages

        if membership_req.cancel():
            messages.success(request, _("Your membership request has been cancelled."))
        else:
            messages.warning(request, _("This request has already been processed."))
        return redirect(
            self.url + self.reverse_subpage("membership_requests")
        )

    # ------------------------------------------------------------------
    # Public profile (no login required)
    # ------------------------------------------------------------------

    @route(r"^(?P<code>[0-9a-f]{16})/$", name="public_profile")
    def public_profile_view(self, request, code):
        from django.http import Http404

        try:
            member = ClubUser.objects.get(
                profile_code=code, public_profile=True, is_active=True
            )
        except ClubUser.DoesNotExist:
            raise Http404

        viewer = request.user if request.user.is_authenticated else None
        visible_name = member.get_visible_name(viewer=viewer)

        return self.render(
            request,
            template="account/public_profile.html",
            context_overrides={
                "member": member,
                "visible_name": visible_name,
                "page": self,
            },
        )
