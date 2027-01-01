"""
What follows when a registration ends or gets smaller, whoever does it and wherever.

The person hears about a cancellation of the staff, the free places go to the waiting
list and a card payment that is still open is closed.
"""

import logging
from copy import copy

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override
from django_q.tasks import async_task

from apps.events.models import EventRegistration
from apps.events.signals import send_guest_email
from apps.events.utils import promote_from_waitlist
from apps.notifications import services

logger = logging.getLogger(__name__)


def cancel_registration(pk, *, only_overdue=False, tell=True):
    """Returns False if there was nothing to cancel, for example it is already paid."""
    change = mark_cancelled(pk, only_overdue=only_overdue)
    if change is None:
        return False
    after_change(*change, tell=tell)
    return True


def mark_cancelled(pk, *, only_overdue=False):
    """
    Only the change in the database, for who has a larger transaction open: the caller gives
    the result to ``after_change`` when it has ended. None if there was nothing to cancel.
    """
    with transaction.atomic():
        # Locked: a promotion at the same moment must not bring it back.
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if registration.status == "cancelled" or (
            only_overdue and not registration.is_overdue
        ):
            return None
        before = copy(registration)
        registration.status = "cancelled"
        registration.save(update_fields=["status"])
    return before, registration


def after_change(before, after, *, tell=True):
    """Compare a registration as it was with what is stored now, after the commit."""
    cancelled = after.status == "cancelled" != before.status
    if cancelled:
        close_open_checkout(after)

    # Nobody can take a place at an event that is over, and there is nothing to tell.
    if before.event.original.start_date <= timezone.now():
        return
    if before.holds_seats and (
        not after.holds_seats
        or after.seats < before.seats
        or after.event.translation_key != before.event.translation_key
    ):
        promote_from_waitlist(before.event)
    if cancelled and tell:
        try:
            _tell_the_person(after)
        except Exception:
            logger.exception(
                "Failed to announce the cancellation of registration %s", after.pk
            )


def close_open_checkout(registration):
    """The page of Stripe stays open for a day: nobody should pay there for nothing."""
    if (
        registration.payment_provider == "stripe"
        and registration.payment_session_id
        and registration.payment_status in ("pending", "expired")
    ):
        async_task(
            "apps.events.payment.close_stripe_checkout", registration.payment_session_id
        )


def _tell_the_person(registration):
    event = registration.event
    if not registration.user:
        with override(event.locale.language_code):
            send_guest_email(registration)
        return

    if registration.payment_status == "expired":
        kind = "payment_expired"
        title = _("Payment expired: {event}")
        body = _(
            "Your bank transfer for {event} was not received in time. "
            "Your registration has been cancelled."
        )
    else:
        kind = "registration_cancelled"
        title = _("Registration cancelled: {event}")
        body = _(
            "The club has cancelled your registration for {event}. If you did not "
            "expect this, please contact the club."
        )
    services.create_notification(
        notification_type=kind,
        title=lambda: title.format(event=event.title),
        body=lambda: body.format(event=event.title),
        recipients=[registration.user],
        channels=["email"],
        content_object=registration,
    )
