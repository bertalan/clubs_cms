"""
Models for the events app.

Provides EventRegistration for event sign-ups, PricingTier for
time-based pricing (as an Orderable linked to EventDetailPage),
and EventFavorite for user bookmarks.
"""

from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Case, Exists, F, OuterRef, Q, Sum, When
from django.db.models.functions import Greatest
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel
from wagtail.models import Page, Site


# ---------------------------------------------------------------------------
# Status choices
# ---------------------------------------------------------------------------

REGISTRATION_STATUS_CHOICES = [
    ("registered", pgettext_lazy("event registration", "Registered")),
    ("confirmed", pgettext_lazy("event registration", "Confirmed")),
    ("cancelled", pgettext_lazy("event registration", "Cancelled")),
    ("waitlist", _("Waitlist")),
]

# The statuses that take places away from the limit of the event.
SEAT_STATUSES = ("registered", "confirmed")

# A weekend, for the events whose page has no end date.
DAYS_WITHOUT_AN_END = timedelta(days=3)

# Who opened the page of a provider before the deadline can finish there. The site waits twice
# as long before it closes the registration, so a payment that has just begun does not meet it.
TIME_TO_FINISH = timedelta(minutes=30)

PAYMENT_STATUS_CHOICES = [
    ("pending", _("Pending")),
    ("paid", _("Paid")),
    ("refunded", _("Refunded")),
    ("expired", _("Expired")),
]

PAYMENT_PROVIDER_CHOICES = [
    ("stripe", _("Stripe")),
    ("paypal", _("PayPal")),
    ("bank_transfer", _("Bank Transfer")),
    ("free", _("Free")),
]


# ---------------------------------------------------------------------------
# 1. EventRegistration
# ---------------------------------------------------------------------------


class EventQuerySet(models.QuerySet):
    def of_event(self, event):
        """
        What people did from any language version of the page of the event.

        Each language has a page of its own, with the same translation key.
        """
        return self.filter(event__translation_key=event.translation_key)


def leave_to_other_languages(collector, field, sub_objs, using):
    """
    ``on_delete``: a removed page leaves its registrations to another language.

    They are removed with the last version of the page, when the event is gone.
    """
    from apps.events.utils import original_version
    from apps.website.models import EventDetailPage

    leaving = {
        page.pk
        for model, pages in collector.data.items()
        if issubclass(model, Page)
        for page in pages
    }
    by_page = defaultdict(list)
    for obj in sub_objs:
        by_page[getattr(obj, field.attname)].append(obj)

    pages = EventDetailPage.objects.using(using)
    for page in pages.filter(pk__in=by_page):
        others = pages.filter(translation_key=page.translation_key).exclude(pk__in=leaving)
        heir = original_version(others)
        if heir:
            collector.add_field_update(field, heir.pk, by_page[page.pk])
        else:
            models.CASCADE(collector, field, by_page[page.pk], using)


class EventRegistrationQuerySet(EventQuerySet):
    def holding_seats(self):
        """The registrations whose people have a place at the event."""
        return self.filter(status__in=SEAT_STATUSES)

    def overdue(self):
        """The same as ``EventRegistration.is_overdue``."""
        return self.holding_seats().filter(payment_status="expired")

    def after_the_deadline(self):
        """Nobody has paid in time. Who chose a transfer can have nothing more to pay."""
        return self.holding_seats().filter(
            Q(payment_provider="bank_transfer") | Q(payment_amount__gt=0),
            payment_status="pending",
            payment_expires_at__lte=timezone.now(),
        )

    def closed_by_the_site(self):
        """Nobody paid in time. Not any more if staff opened the registration again."""
        return self.filter(status="cancelled", closed_by_site_at__isnull=False)

    def paid_as_a_test(self):
        """Those whose payment was made with the test keys. Also if it was given back."""
        payment = MoneyMovement.objects.filter(
            registration=OuterRef("pk"),
            provider=OuterRef("payment_provider"),
            session_id=OuterRef("payment_session_id"),
            is_test=True,
        )
        return self.filter(Exists(payment), payment_status__in=("paid", "refunded"))

    def with_test_mark(self):
        """For the lists: ``was_a_test`` is the same as ``is_test_payment``."""
        tests = EventRegistration.objects.paid_as_a_test()
        return self.annotate(was_a_test=Exists(tests.filter(pk=OuterRef("pk"))))

    def with_stripe_page(self):
        """Those with a place and an ``EventRegistration.stripe_page``."""
        return (
            self.holding_seats()
            .filter(
                Q(payment_provider="stripe") | Q(payment_session_id__startswith="cs_"),
                payment_status__in=("pending", "expired"),
            )
            .exclude(payment_session_id="")
        )

    def with_money_of_paypal(self):
        """Those to pay whose order is in the book: staff took them back to pending."""
        order = MoneyMovement.objects.filter(
            registration=OuterRef("pk"),
            provider="paypal",
            session_id=OuterRef("payment_session_id"),
        )
        return self.holding_seats().filter(
            Exists(order), payment_provider="paypal", payment_status__in=("pending", "expired")
        ).exclude(payment_session_id="")

    def ending_since(self, moment):
        """
        The registrations to the events that end at or after this moment.

        For the jobs that delete personal data, so in doubt the event still goes on: the
        latest date of all the language versions counts, and without an end date it lasts
        ``DAYS_WITHOUT_AN_END``.
        """
        from apps.website.models import EventDetailPage

        pages = EventDetailPage.objects.filter(
            Q(start_date__gte=moment)
            | Q(end_date__gte=moment)
            | Q(end_date=None, start_date__gte=moment - DAYS_WITHOUT_AN_END)
        )
        return self.filter(event__translation_key__in=pages.values("translation_key"))

    def seats(self):
        """Count the people of these registrations, as ``EventRegistration.seats``."""
        people = (
            1
            + Greatest(F("guests"), 0)
            + Case(When(has_passenger=True, then=1), default=0)
        )
        return self.aggregate(total=Sum(people, default=0))["total"]


class EventRegistration(models.Model):
    """
    Tracks a user's registration for an event.

    ``event`` is the page the person used, in one language. The event is the same
    in all of them: count and search with ``EventRegistration.objects.of_event()``.

    Supports both authenticated users and guest registrations (user=null).
    Includes optional passenger/companion information for motorcycle events.
    """

    event = models.ForeignKey(
        "website.EventDetailPage",
        on_delete=leave_to_other_languages,
        related_name="registrations",
        verbose_name=_("Event"),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="event_registrations",
        verbose_name=_("User"),
        help_text=_(
            "Empty for a guest registration. The guest's name and email are "
            "then in the Guest info tab."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=REGISTRATION_STATUS_CHOICES,
        default="registered",
        verbose_name=_("Status"),
    )
    registered_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Registered at"),
    )
    guests = models.IntegerField(
        default=0,
        verbose_name=_("Number of guests"),
        help_text=_(
            "Extra people coming with the registrant, not counting a passenger. "
            "Each one is charged the per-person price at registration."
        ),
    )
    guest_names = models.TextField(
        blank=True,
        verbose_name=_("Guest names"),
        help_text=_("Names of the extra people, one per line."),
    )
    notes = models.TextField(
        blank=True,
        verbose_name=_("Notes"),
        help_text=_(
            "Written by the registrant: requests for the organizers. The site empties them "
            "when the event is over."
        ),
    )
    payment_status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default="pending",
        verbose_name=_("Payment status"),
    )
    payment_provider = models.CharField(
        max_length=20,
        choices=PAYMENT_PROVIDER_CHOICES,
        blank=True,
        default="",
        verbose_name=_("Payment provider"),
    )
    payment_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Payment ID"),
    )
    payment_session_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Payment session ID"),
    )
    payment_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        verbose_name=_("Payment amount"),
    )
    # What a provider really took, if it says so. The price can change after the payment.
    paid_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Amount paid"),
    )
    payment_reference = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Payment reference"),
    )
    payment_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Payment expires at"),
    )
    # The deadline that the last message to the person said, and that message if it went
    # through the queue: it counts only if it has left. See apps/events/closing.py.
    told_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Payment deadline that the person was told"),
    )
    told_with = models.ForeignKey(
        "notifications.NotificationQueue",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
        verbose_name=_("Message with the payment deadline"),
    )
    # Nobody paid in time and the site closed it. Empty again if staff change the status.
    closed_by_site_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Cancelled by the site on"),
    )
    # Empty for a payment from before the site wrote it down.
    paid_on = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Paid on"),
        help_text=_(
            "The day when the money arrived. The site writes the present day if you set the "
            "payment to paid and leave this empty. For a bank transfer, write the day of the "
            "bank."
        ),
    )
    refunded_on = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Refunded on"),
        help_text=_(
            "The day when the club gave the money back. The site writes the present day if "
            "you set the payment to refunded and leave this empty."
        ),
    )

    # ---- What the person accepted. Empty if there was nothing to accept ----
    conditions = models.ForeignKey(
        "events.AcceptedConditions",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="registrations",
        verbose_name=_("Accepted conditions of sale"),
    )
    conditions_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Conditions accepted at"),
    )

    # ---- Guest registration fields (when user is null) ----
    language = models.CharField(
        max_length=10,
        blank=True,
        default="",
        db_default="",
        editable=False,
        verbose_name=_("Language of the emails"),
    )
    email = models.CharField(
        max_length=254,
        blank=True,
        verbose_name=_("Email"),
        help_text=_(
            "Guest registrations only. The registration confirmation is sent "
            "to this address."
        ),
    )
    first_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name=_("First name"),
    )
    last_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name=_("Last name"),
    )

    # ---- Passenger / companion fields ----
    has_passenger = models.BooleanField(
        default=False,
        verbose_name=_("Has passenger"),
    )
    passenger_is_member = models.BooleanField(
        default=False,
        verbose_name=_("Passenger is a member"),
        help_text=_(
            "If on, the passenger is picked in Passenger (member). If off, the "
            "passenger's details are typed in the fields below."
        ),
    )
    passenger_member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="passenger_registrations",
        verbose_name=_("Passenger (member)"),
    )
    passenger_first_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name=_("Passenger first name"),
    )
    passenger_last_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name=_("Passenger last name"),
    )
    passenger_email = models.CharField(
        max_length=254,
        blank=True,
        verbose_name=_("Passenger email"),
    )
    passenger_phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name=_("Passenger phone"),
    )
    passenger_emergency_contact = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Passenger emergency contact"),
        help_text=_(
            "Name and phone number to call in an emergency. "
            "Example: Anna Verdi +39 340 7654321"
        ),
    )

    objects = EventRegistrationQuerySet.as_manager()

    class Meta:
        verbose_name = _("Event Registration")
        verbose_name_plural = _("Event Registrations")
        ordering = ["-registered_at"]
        permissions = [
            ("export_eventregistration", "Can export the people registered for an event"),
            ("export_payments", "Can export the payments for the accountant"),
        ]

    def __str__(self):
        user_display = self.user or self.email or _("Guest")
        return f"{user_display} - {self.event} ({self.get_status_display()})"

    @property
    def seats(self):
        """The people of this registration: the registrant, the guests, the passenger."""
        return 1 + max(self.guests, 0) + bool(self.has_passenger)

    @property
    def holds_seats(self):
        return self.status in SEAT_STATUSES

    @property
    def guest_language(self):
        """
        The language of the emails to a guest: the one of the page of the form.

        The registrations without it, older or made by staff, have the one of the event.
        """
        if self.language in dict(settings.LANGUAGES):
            return self.language
        return self.event.locale.language_code

    @property
    def awaits_payment(self):
        """Who waits for a place, or has cancelled, has nothing to pay."""
        return (
            self.holds_seats
            and self.payment_amount > 0
            and self.payment_status in ("pending", "expired")
        )

    @property
    def has_money(self):
        """The club has been paid for it and has not given the money back."""
        return self.payment_status == "paid" and self.received_amount > 0

    @property
    def received_amount(self):
        """What the club has of this payment, not the price: that can change afterwards."""
        from apps.events import ledger

        return ledger.held_for(self)

    @property
    def real_amount(self):
        """The same without the payments made with the test keys: there no money has moved."""
        from apps.events import ledger

        return ledger.real_money_of(self) if self.pk else 0

    @property
    def paid_before_note(self):
        """
        For who had paid and has to pay now, for example another price: the message says the same.
        """
        from apps.events.transfers import STILL_TO_PAY

        if not (self.awaits_payment and self.movements.exists()):
            return ""
        return STILL_TO_PAY["changed"].format(event=self.event.localized.title)

    @property
    def own_amount(self):
        """Without the payments that staff already have to decide about."""
        from apps.events import ledger

        return ledger.own_money_of(self)

    @property
    def is_test_payment(self):
        """It was paid with the test keys of the provider, so no money has moved."""
        return EventRegistration.objects.paid_as_a_test().filter(pk=self.pk).exists()

    @property
    def payment_question(self):
        """
        The payment that stops this registration, or None.

        PayPal did not say what happened, or the person paid too little. Until somebody
        decides, nobody should pay again.
        """
        if not self.awaits_payment:
            return None
        return (
            self.late_payments.waiting().filter(reason__in=["unverified", "too_little"]).first()
        )

    @property
    def stripe_page(self):
        """
        The session of the card payment that the person opened and has not finished, or "".

        Also if the person then chose a transfer: the page of Stripe still takes money.
        """
        unpaid = self.payment_status in ("pending", "expired")
        stripe = self.payment_provider == "stripe" or self.payment_session_id.startswith("cs_")
        return self.payment_session_id if unpaid and stripe else ""

    @property
    def chose_transfer(self):
        """Also when the person then tried to pay in another way."""
        return self.payment_provider == "bank_transfer" or bool(self.payment_reference)

    @property
    def awaits_transfer(self):
        return (
            self.holds_seats
            and self.payment_provider == "bank_transfer"
            and self.payment_status in ("pending", "expired")
        )

    @property
    def is_overdue(self):
        """
        Nobody paid in time and staff have not decided yet.

        The transfer did not arrive, or the person never finished paying in another way.
        """
        return self.holds_seats and self.payment_status == "expired"

    @property
    def closes_by_itself(self):
        """
        Whether the site closes it if nobody pays in time: see apps/events/closing.py.

        What is already "expired" waits for the staff.
        """
        from apps.events.closing import why_staff_decide

        return (
            self.awaits_payment
            and self.payment_status == "pending"
            and not why_staff_decide(self)
        )

    def _is_late(self, more_time=timedelta(0)):
        deadline = self.payment_expires_at
        return deadline is not None and deadline + more_time <= timezone.now()

    @property
    def is_too_late_to_pay(self):
        """The site takes no payment any more. A bank transfer can still be on its way."""
        return self.awaits_payment and (self.is_overdue or self._is_late())

    @property
    def is_too_late_to_finish(self):
        """The same for a payment that the person had opened before the deadline."""
        return self.awaits_payment and self._is_late(TIME_TO_FINISH)

    @property
    def is_time_over(self):
        """Who had opened a payment has had the time to finish, and the site to write it down."""
        return self._is_late(2 * TIME_TO_FINISH if self.payment_session_id else timedelta(0))


class AcceptedConditions(models.Model):
    """
    A version of the conditions of sale that somebody has accepted, word for word.

    A new text is a new row and a row never changes. See apps/events/conditions.py.
    """

    digest = models.CharField(max_length=64, unique=True, editable=False)
    language = models.CharField(max_length=10, verbose_name=_("Language"))
    title = models.CharField(max_length=255, verbose_name=_("Title"))
    text = models.TextField(verbose_name=_("Text"))
    published_at = models.DateTimeField(verbose_name=_("Published at"))

    class Meta:
        verbose_name = _("Accepted conditions of sale")
        verbose_name_plural = _("Accepted conditions of sale")
        ordering = ["-published_at", "-pk"]

    def __str__(self):
        return f"{self.title} ({self.language}, {timezone.localdate(self.published_at)})"


class CheckoutFailure(models.Model):
    """
    Somebody wanted to pay, and the page of the provider did not open or does not exist any more.

    Perhaps nobody can pay, for example because of a wrong key. Then the site closes nothing: see
    apps/events/closing.py.
    """

    # Empty if the person has then paid, or tried to, in another way.
    registration = models.ForeignKey(
        EventRegistration,
        on_delete=models.CASCADE,
        null=True,
        related_name="checkout_failures",
        verbose_name=_("Registration"),
    )
    site = models.ForeignKey(
        "wagtailcore.Site", on_delete=models.CASCADE, related_name="+", verbose_name=_("Site")
    )
    provider = models.CharField(
        max_length=20, choices=PAYMENT_PROVIDER_CHOICES, verbose_name=_("Payment provider")
    )
    failed_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Failed on"))
    # Since then somebody has opened a payment there: it was only this person who could not.
    is_solved = models.BooleanField(default=False, verbose_name=_("It works again"))

    class Meta:
        verbose_name = _("Payment that did not open")
        verbose_name_plural = _("Payments that did not open")
        ordering = ["failed_at", "pk"]

    def __str__(self):
        return f"{self.get_provider_display()} ({timezone.localdate(self.failed_at)})"


class LatePaymentQuerySet(models.QuerySet):
    def waiting(self):
        """The payments that staff still have to decide about."""
        return self.filter(decision="")

    def to_ask(self):
        """
        The orders of PayPal to look at again.

        Staff can answer that nothing has arrived, but a pending payment can still end.
        About the others the site asks for a week more.
        """
        last_week = Q(decided_at__gt=timezone.now() - timedelta(days=7))
        return self.filter(Q(decision="") | ~Q(payment_id="") | last_week, reason="unverified")


class LatePayment(models.Model):
    """
    Money that staff have to decide about.

    It arrived when no registration was waiting for it, or it is less than the price, or the
    person then cancelled the registration, or PayPal never said if it arrived.

    It stays when the registration or the event is deleted, so it has the title of the
    event. The payer is not here: the provider shows who it is, by the payment ID. For a
    bank transfer the ID is its reference.
    """

    REASON_CHOICES = [
        ("no_place", _("The registration is cancelled or on the waiting list.")),
        ("paid", _("The registration was already paid.")),
        ("offline", _("The event is no longer online.")),
        ("unknown", _("The registration no longer exists.")),
        ("cancelled", _("The person paid and then cancelled the registration.")),
        ("unverified", _("PayPal has not said if the payment has arrived.")),
        ("too_little", _("The person paid less than the price.")),
    ]
    DECISION_CHOICES = [
        ("refunded", _("Refunded")),
        ("kept", _("No refund")),
        ("not_arrived", _("It has not arrived")),
    ]

    provider = models.CharField(
        max_length=20,
        choices=PAYMENT_PROVIDER_CHOICES,
        verbose_name=_("Payment provider"),
    )
    session_id = models.CharField(
        max_length=255, verbose_name=_("Payment session ID")
    )
    payment_id = models.CharField(
        max_length=255, blank=True, verbose_name=_("Payment ID")
    )
    amount = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, verbose_name=_("Amount")
    )
    registration = models.ForeignKey(
        EventRegistration,
        on_delete=models.SET_NULL,
        null=True,
        related_name="late_payments",
        verbose_name=_("Registration"),
    )
    event_title = models.CharField(
        max_length=255, blank=True, verbose_name=_("Event")
    )
    reason = models.CharField(
        max_length=20, choices=REASON_CHOICES, verbose_name=_("Reason")
    )
    received_at = models.DateTimeField(
        auto_now_add=True, verbose_name=_("Received at")
    )
    # Only if the payment had been accepted: ``received_at`` is the day of the question.
    paid_on = models.DateField(null=True, editable=False, verbose_name=_("Paid on"))
    decision = models.CharField(
        max_length=20,
        choices=DECISION_CHOICES,
        blank=True,
        verbose_name=_("Decision"),
    )
    decided_at = models.DateTimeField(null=True, verbose_name=_("Decided at"))
    is_test = models.BooleanField(default=False, verbose_name=_("Made with the test keys"))
    # Whose account has the money. Empty for the payments from before this was written down.
    site = models.ForeignKey(
        "wagtailcore.Site",
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
        verbose_name=_("Site"),
    )

    objects = LatePaymentQuerySet.as_manager()

    class Meta:
        ordering = ["received_at", "pk"]
        constraints = [
            # A provider can report the same payment more than once. Who cancels can have
            # paid by bank transfer, which has no session.
            models.UniqueConstraint(
                fields=["provider", "session_id"],
                condition=~Q(reason="cancelled"),
                name="one_late_payment_per_session",
            )
        ]

    def __str__(self):
        return f"{self.provider} {self.payment_id or self.session_id}"

    @property
    def is_pending(self):
        """PayPal calls it pending. Only then a payment in doubt has the ID of a payment."""
        return self.reason == "unverified" and bool(self.payment_id)


class MoneyMovement(models.Model):
    """
    Money that the club received for an event or gave back: one row each time.

    The accounts of the club read only these rows. A row repeats what it needs of the event
    and of the person, so the past stays as it was when they change or go. Only
    ``apps/events/ledger.py`` writes here. It never changes the money of a row: what was wrong
    gets a new row that puts it right.
    """

    KIND_CHOICES = [
        ("received", _("Received")),
        ("refunded", _("Refunded")),
        ("correction", _("Correction")),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES, verbose_name=_("Movement"))
    # Above zero if the club has more money after it, so a sum is what the club has.
    amount = models.DecimalField(max_digits=8, decimal_places=2, verbose_name=_("Amount"))
    moved_at = models.DateTimeField(db_index=True, verbose_name=_("Day"))
    # Payments from before the site wrote down the day have the one of the registration.
    day_is_known = models.BooleanField(default=True, verbose_name=_("The day is sure"))
    # A correction is about the money that arrived, or about the money that went back.
    is_about_a_refund = models.BooleanField(default=False, verbose_name=_("About a refund"))
    written_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Written down on"))
    site = models.ForeignKey(
        "wagtailcore.Site",
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name=_("Site"),
    )
    site_name = models.CharField(max_length=255, blank=True, verbose_name=_("Site"))
    provider = models.CharField(
        max_length=20,
        choices=PAYMENT_PROVIDER_CHOICES,
        blank=True,
        verbose_name=_("Payment provider"),
    )
    # Only for the money that the provider itself reported: it has one payment in a session.
    session_id = models.CharField(
        max_length=255, blank=True, verbose_name=_("Payment session ID")
    )
    payment_id = models.CharField(max_length=255, blank=True, verbose_name=_("Payment ID"))
    transfer_reference = models.CharField(
        max_length=255, blank=True, verbose_name=_("Payment reference")
    )
    # As the provider said, or the keys that asked it. Never the settings of a later day.
    is_test = models.BooleanField(default=False, verbose_name=_("Made with the test keys"))
    event_title = models.CharField(max_length=255, blank=True, verbose_name=_("Event"))
    event_day = models.DateField(null=True, verbose_name=_("Day of the event"))
    # As staff read it in the list. Empty when nobody could find it any more by the person.
    person = models.CharField(max_length=255, blank=True, verbose_name=_("Name"))
    # It stays when the name goes: the accountant finds the member in the register of the club.
    member_number = models.CharField(
        max_length=50, blank=True, verbose_name=_("Membership card number")
    )
    registration = models.ForeignKey(
        EventRegistration,
        on_delete=models.SET_NULL,
        null=True,
        related_name="movements",
        verbose_name=_("Registration"),
    )

    class Meta:
        verbose_name = _("Movement of money")
        verbose_name_plural = _("Movements of money")
        ordering = ["moved_at", "pk"]
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "session_id"],
                condition=Q(kind="received") & ~Q(session_id=""),
                name="each_payment_arrives_once",
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.amount} {self.payment_id or self.transfer_reference}".strip()


# ---------------------------------------------------------------------------
# 2. PricingTier (Orderable, linked to EventDetailPage)
# ---------------------------------------------------------------------------


class PricingTier(ClusterableModel):
    """
    Time-based pricing tier for an event.

    Each tier defines a time offset before the event start and an
    associated discount.  Tiers are evaluated from the longest offset
    to the shortest: the first tier whose deadline has not yet passed
    is the active one.
    """

    event_page = ParentalKey(
        "website.EventDetailPage",
        on_delete=models.CASCADE,
        related_name="pricing_tiers",
        verbose_name=_("Event page"),
    )
    days_before = models.IntegerField(
        default=0,
        verbose_name=_("Days before event"),
        help_text=_(
            "Days, hours and minutes together set when this tier ends, counted "
            "back from the event start. The total must be greater than zero."
        ),
    )
    hours_before = models.IntegerField(
        default=0,
        verbose_name=_("Hours before event"),
    )
    minutes_before = models.IntegerField(
        default=0,
        verbose_name=_("Minutes before event"),
    )
    discount_percent = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Discount percent"),
        help_text=_(
            "Discount on the base fee while this tier is active, added to any "
            "member discount. Example: 20"
        ),
    )
    label = models.CharField(
        max_length=100,
        verbose_name=_("Label"),
        help_text=_(
            "Shown with the price on the registration form while this tier is "
            "active. Example: Early bird"
        ),
    )
    is_deadline = models.BooleanField(
        default=False,
        verbose_name=_("Is registration deadline"),
        help_text=_("If checked, registration closes when this tier expires."),
    )

    panels = [
        FieldPanel("label"),
        FieldPanel("days_before"),
        FieldPanel("hours_before"),
        FieldPanel("minutes_before"),
        FieldPanel("discount_percent"),
        FieldPanel("is_deadline"),
    ]

    class Meta:
        verbose_name = _("Pricing Tier")
        verbose_name_plural = _("Pricing Tiers")
        ordering = ["-days_before", "-hours_before", "-minutes_before"]

    def __str__(self):
        return f"{self.label} ({self.discount_percent}%)"

    @property
    def total_minutes(self):
        """Return the total offset in minutes for comparison."""
        return (self.days_before * 1440) + (self.hours_before * 60) + self.minutes_before

    def clean(self):
        super().clean()
        if self.total_minutes <= 0:
            raise ValidationError(
                _("The time offset must be greater than zero.")
            )


# ---------------------------------------------------------------------------
# 3. EventFavorite
# ---------------------------------------------------------------------------


class EventFavorite(models.Model):
    """
    Allows a user to bookmark / favorite an event, in all its languages.

    Unique together on (user, event) prevents duplicate bookmarks.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorite_events",
        verbose_name=_("User"),
    )
    event = models.ForeignKey(
        "website.EventDetailPage",
        on_delete=models.CASCADE,
        related_name="favorited_by",
        verbose_name=_("Event"),
    )
    added_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Added at"),
    )

    objects = EventQuerySet.as_manager()

    class Meta:
        verbose_name = _("Event Favorite")
        verbose_name_plural = _("Event Favorites")
        unique_together = [("user", "event")]
        ordering = ["-added_at"]

    def __str__(self):
        return f"{self.user} - {self.event}"
