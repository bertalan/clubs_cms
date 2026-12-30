"""
Bank transfers that did not arrive in time.

The site cancels nothing by itself: the hourly job marks the registration as
expired and tells staff, who decide on a page of the admin. Until then the people
keep their places, because the transfer may be on its way.
"""

import logging

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override

from apps.events.models import EventRegistration
from apps.events.signals import send_guest_email
from apps.events.utils import promote_from_waitlist
from apps.notifications import services

logger = logging.getLogger(__name__)


def flag_overdue_transfer(pk, staff):
    """Mark an unpaid registration as expired and tell staff, once. Returns if it did."""
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if (
            not registration.awaits_transfer
            or registration.is_overdue
            or registration.payment_expires_at > timezone.now()
        ):
            return False
        registration.payment_status = "expired"
        registration.save(update_fields=["payment_status"])
        # A run after a long stop also finds events that are over.
        if registration.event.original.start_date > timezone.now():
            _tell_staff(registration, staff)
    return True


def mark_transfer_received(pk):
    """Set the registration to paid. Returns False if it waits for no transfer."""
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if not registration.awaits_transfer:
            return False
        registration.payment_status = "paid"
        registration.save(update_fields=["payment_status"])
    return True


def cancel_overdue_registration(pk):
    """
    Cancel the registration, tell the person and give the places to the waiting list.

    Returns False if the registration is not overdue, for example already paid.
    """
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if not registration.is_overdue:
            return False
        registration.status = "cancelled"
        registration.save(update_fields=["status"])

    # Nobody can take a place at an event that is over, and there is nothing to tell.
    if registration.event.original.start_date > timezone.now():
        promote_from_waitlist(registration.event)
        try:
            _tell_the_person(registration)
        except Exception:
            logger.exception(
                "Failed to announce the cancellation of registration %s", pk
            )
    return True


def _tell_staff(registration, staff):
    event = registration.event
    services.create_notification(
        notification_type="payment_expired",
        title=lambda: _("Overdue bank transfer: {event}").format(event=event.title),
        body=lambda: _(
            "The bank transfer with reference {ref} for {event} did not arrive by "
            "{date}. The registration keeps its places until you decide: mark the "
            "transfer as received or cancel the registration."
        ).format(
            ref=registration.payment_reference or "-",
            event=event.title,
            date=date_format(timezone.localtime(registration.payment_expires_at)),
        ),
        url=reverse("events_transfer_decision", args=[registration.pk]),
        recipients=staff,
        channels=["email"],
        content_object=registration,
    )


def _tell_the_person(registration):
    event = registration.event
    if not registration.user:
        with override(event.locale.language_code):
            send_guest_email(registration)
        return

    services.create_notification(
        notification_type="payment_expired",
        title=lambda: _("Payment expired: {event}").format(event=event.title),
        body=lambda: _(
            "Your bank transfer for {event} was not received in time. "
            "Your registration has been cancelled."
        ).format(event=event.title),
        recipients=[registration.user],
        channels=["email"],
        content_object=registration,
    )
