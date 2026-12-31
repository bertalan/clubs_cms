"""
Bank transfers that did not arrive in time.

The site cancels nothing by itself: the hourly job marks the registration as
expired and tells staff, who decide on a page of the admin. Until then the people
keep their places, because the transfer may be on its way.
"""

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from apps.events.cancellations import cancel_registration, close_open_checkout
from apps.events.models import EventRegistration
from apps.events.payment import tell_payment_arrived
from apps.events.staff import tell_staff


def flag_overdue_transfer(pk):
    """Mark an unpaid registration as expired. Returns if it did."""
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
    return True


def tell_staff_about_transfer(registration):
    """One notice for each registration, also if this runs every hour."""
    event = registration.event
    # A run after a long stop also finds events that are over.
    if event.original.start_date <= timezone.now():
        return
    tell_staff(
        registration,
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
    )


def mark_transfer_received(pk):
    """
    Set the registration to paid. Returns False if it waits for no transfer.

    Also if the person tried to pay by card after the deadline and did not finish.
    """
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if not (registration.awaits_transfer or registration.is_overdue):
            return False
        close_open_checkout(registration)
        registration.payment_status = "paid"
        registration.payment_provider = "bank_transfer"
        registration.save(update_fields=["payment_status", "payment_provider"])
    tell_payment_arrived(registration)
    return True


def cancel_overdue_registration(pk):
    """Returns False if the registration is not overdue, for example already paid."""
    return cancel_registration(pk, only_overdue=True)
