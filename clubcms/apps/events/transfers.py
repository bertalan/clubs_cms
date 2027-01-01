"""
Payments that did not arrive in time: a bank transfer, or nobody finished paying.

The site cancels nothing by itself: the hourly job marks the registration as
expired and tells staff, who decide on a page of the admin. Until then the people
keep their places, because the transfer may be on its way.
"""

from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from apps.events import ledger
from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration
from apps.events.payment import (
    ask_about_other_payments,
    close_open_checkout,
    give_deadline,
    payment_settings_of,
    report_to_staff,
    tell_payment_arrived,
)
from apps.events.staff import tell_staff


def give_missing_deadlines():
    """
    Registrations to pay that have no deadline get one from now.

    Those made before the site gave deadlines, or while it had no way to pay, and those
    that staff add by hand.
    """
    without = (
        EventRegistration.objects.holding_seats()
        .ending_since(timezone.now())
        .filter(payment_status="pending", payment_amount__gt=0, payment_expires_at=None)
    )
    settings_of = {}  # by event: each site has its own ways to pay
    for found in list(without.select_related("event")):
        if found.event_id not in settings_of:
            settings_of[found.event_id] = payment_settings_of(found.event)
        payment_settings = settings_of[found.event_id]
        if not payment_settings.available_providers:
            continue
        with transaction.atomic():
            registration = EventRegistration.objects.select_for_update().get(pk=found.pk)
            if registration.event.original.start_date > timezone.now() and give_deadline(
                registration, payment_settings
            ):
                registration.save(update_fields=["payment_expires_at"])


def flag_overdue_payment(pk):
    """Mark an unpaid registration as expired. Returns if it did."""
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if (
            not (registration.awaits_transfer or registration.awaits_payment)
            or registration.is_overdue
            or not registration.payment_expires_at
            or registration.payment_expires_at > timezone.now()
            # Staff already have this one among the payments to check.
            or registration.payment_question
        ):
            return False
        registration.payment_status = "expired"
        registration.save(update_fields=["payment_status"])
    return True


def tell_staff_about_overdue(registration):
    """One notice for each registration and deadline, also if this runs every hour."""
    event = registration.event
    # A run after a long stop also finds events that are over. But who registers on the last
    # day has time until the event starts.
    if event.original.start_date <= timezone.now() - timedelta(days=2):
        return
    if registration.chose_transfer:
        title = _("Overdue bank transfer: {event}")
        body = _(
            "The bank transfer with reference {ref} for {event} did not arrive by "
            "{date}. The registration keeps its places until you decide: mark the "
            "transfer as received or cancel the registration."
        )
    else:
        title = _("Overdue payment: {event}")
        body = _(
            "Somebody registered for {event} and had to pay by {date}, but has paid "
            "nothing on the site. The registration keeps its places until you decide: "
            "mark the payment as received or cancel the registration."
        )
    tell_staff(
        registration,
        title=lambda: title.format(event=event.title),
        body=lambda: body.format(
            ref=registration.payment_reference or "-",
            event=event.title,
            date=date_format(timezone.localtime(registration.payment_expires_at)),
        ),
        url=reverse("events_transfer_decision", args=[registration.pk]),
        since=registration.payment_expires_at,
    )


def mark_payment_received(pk):
    """
    Set the registration to paid. Returns False if nobody has to decide about it.

    Also if the person tried to pay by card after the deadline and did not finish. Who
    never chose a transfer has paid outside the site, for example in cash: then the book
    gets only what was missing.
    """
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if not (registration.awaits_transfer or registration.is_overdue):
            return False
        close_open_checkout(registration)
        registration.payment_status = "paid"
        registration.payment_provider = "bank_transfer" if registration.chose_transfer else ""
        registration.paid_on = timezone.localdate()
        others = []
        if registration.chose_transfer:
            # It has arrived, whatever the club had before: staff decide about that.
            others = ask_about_other_payments(registration)
            if others:
                registration.payment_id = ""
            registration.payment_session_id, registration.paid_amount = "", None
            ledger.marked_as_received(registration)
        else:
            ledger.paid_by_hand(registration)
        registration.save(
            update_fields=[
                "payment_status",
                "payment_provider",
                "payment_id",
                "payment_session_id",
                "paid_amount",
                "paid_on",
            ]
        )
    tell_payment_arrived(registration)
    for late in others:
        report_to_staff(late)
    return True


def cancel_overdue_registration(pk):
    """Returns False if the registration is not overdue, for example already paid."""
    return cancel_registration(pk, only_overdue=True)
