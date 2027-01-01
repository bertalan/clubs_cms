"""
The payments of a period, for the accountant of the club: one row for each payment.

Most are in the registration that they paid, also if that is cancelled now or nobody knows any
more whose it was. The others are in ``LatePayment``: a second payment, one that was less than
the price, the one of a registration that no longer exists. A payment in doubt is in neither.
"""

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.events.models import PAYMENT_STATUS_CHOICES, EventRegistration, LatePayment
from apps.events.payment import payment_of

COLUMNS = (
    gettext_lazy("Paid on"),
    gettext_lazy("Event"),
    gettext_lazy("Name"),
    gettext_lazy("Amount expected"),
    gettext_lazy("Amount received"),
    gettext_lazy("Payment provider"),
    gettext_lazy("Payment reference"),
    gettext_lazy("Payment status"),
    gettext_lazy("Amount refunded"),
    gettext_lazy("Refunded on"),
    gettext_lazy("Registered at"),
    gettext_lazy("Notes"),
)


def payments_between(first, last, name_of):
    """
    The rows of the payments that arrived or went back in these days, oldest first.

    A payment from before the site wrote down the day is there by the day of the registration,
    with no day of its own. ``name_of`` says who made a registration.
    """
    days = (first, last)
    registrations = (
        EventRegistration.objects.filter(
            Q(paid_on__range=days)
            | Q(paid_on=None, registered_at__date__range=days)
            | Q(payment_status="refunded", refunded_on__range=days),
            Q(paid_amount__gt=0) | Q(paid_amount=None, payment_amount__gt=0),
            payment_status__in=["paid", "refunded"],
        )
        .exclude(payment_provider="free")
        .select_related("event", "user")
    )
    others = (
        LatePayment.objects.filter(
            Q(paid_on__range=days)
            | Q(paid_on=None, received_at__date__range=days)
            | Q(decision="refunded", decided_at__date__range=days)
        )
        .exclude(reason="unverified")
        .select_related("registration__event", "registration__user")
    )
    rows = [_row_of_registration(registration, name_of) for registration in registrations]
    rows += [_row_of_other(late, name_of) for late in others if not _is_in_registration(late)]
    return sorted(rows, key=lambda row: row[0] or row[10] or first)


def _is_in_registration(late):
    """Whether the registration has this same payment, so it is in the file already."""
    registration = late.registration
    if (
        registration is None
        or registration.payment_status not in ("paid", "refunded")
        or late.reason == "paid"
        # The money went back, and then the person paid again.
        or (late.decision == "refunded" and registration.payment_status == "paid")
    ):
        return False
    there = payment_of(registration)
    return (
        (there["provider"], there["session_id"]) == (late.provider, late.session_id)
        and (bool(late.session_id) or there["payment_id"] == late.payment_id)
    )


def _row_of_registration(registration, name_of):
    refunded = registration.payment_status == "refunded"
    return [
        registration.paid_on,
        registration.event.title,
        name_of(registration),
        registration.payment_amount,
        registration.received_amount,
        _provider(registration.payment_provider, registration.get_payment_provider_display()),
        payment_of(registration)["payment_id"],
        str(registration.get_payment_status_display()),
        registration.received_amount if refunded else None,
        registration.refunded_on if refunded else None,
        timezone.localdate(registration.registered_at),
        "" if registration.holds_seats else str(registration.get_status_display()),
    ]


def _row_of_other(late, name_of):
    registration = late.registration
    refunded = late.decision == "refunded"
    day = late.paid_on
    if day is None and late.reason != "cancelled":
        day = timezone.localdate(late.received_at)
    return [
        day,
        late.event_title,
        name_of(registration) if registration else "",
        # The price was already paid with another payment.
        registration.payment_amount if registration and late.reason != "paid" else None,
        late.amount,
        _provider(late.provider, late.get_provider_display()),
        late.payment_id or late.session_id,
        str(dict(PAYMENT_STATUS_CHOICES)["refunded" if refunded else "paid"]),
        late.amount if refunded else None,
        timezone.localdate(late.decided_at) if refunded else None,
        timezone.localdate(registration.registered_at) if registration else None,
        str(late.get_reason_display()),
    ]


def _provider(provider, name):
    return str(name) if provider else _("Paid outside the site")
