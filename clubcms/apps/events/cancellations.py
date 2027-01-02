"""
What follows when a registration ends, gets smaller or gets a place, whoever does it.

The person hears about what the staff decide, the free places go to the waiting list and
a card payment that is still open is closed. If the person cancels and had paid, staff
decide about the money.
"""

import logging
from copy import copy

from django.db import transaction
from django.utils import timezone
from django.utils.translation import get_language, override
from django.utils.translation import gettext_lazy as _

from apps.events.models import EventRegistration
from apps.events.payment import (
    close_open_checkout,
    closed_note,
    give_days_again,
    report_to_staff,
    tell_payment_arrived,
    tell_to_pay,
    write_down_refund,
)
from apps.events.signals import send_registration_email
from apps.events.utils import announce_promotion, promote_from_waitlist
from apps.notifications import services

logger = logging.getLogger(__name__)


def cancel_registration(pk, *, only_overdue=False, by_the_person=False, by_the_site=False):
    """
    Returns False if there was nothing to cancel, for example it is already paid.

    Who cancels their own registration hears it from ``cancel_own``. If it was paid, staff
    get a message.
    """
    refunds = []
    with transaction.atomic():
        change = mark_cancelled(pk, only_overdue=only_overdue, by_the_site=by_the_site)
        if change is None:
            return False
        if by_the_person:
            refunds = write_down_refund(change[1])

    after_change(*change, tell=not by_the_person)
    for refund in refunds:
        report_to_staff(refund)
    return True


def can_cancel(registration):
    """Whether the person can still cancel it on the site: until the event starts."""
    return (
        registration.status != "cancelled"
        and registration.event.original.start_date >= timezone.now()
    )


def cancel_own(registration):
    """
    The person cancels the registration, signed in or with the address of a guest.

    Returns what to tell them, "" if there was nothing to cancel.
    """
    if not can_cancel(registration) or not cancel_registration(
        registration.pk, by_the_person=True
    ):
        return ""
    registration.refresh_from_db()
    done = _said(registration)
    if registration.user:
        language = services.get_email_language(registration.user, get_language())
    else:
        language = registration.guest_language
    # The address of a guest, or the account of a member, can be in the hands of somebody else.
    with override(language):
        title = _("Registration cancelled: {event}").format(event=registration.event.title)
        not_you = _("If you did not cancel it yourself, write to the club.")
        send_registration_email(registration, news=(title, f"{_said(registration)} {not_you}"))
    return done


def _said(registration):
    if registration.own_amount:
        return str(
            _(
                "Your registration is cancelled. You had already paid: the club "
                "knows it and decides about the refund."
            )
        )
    return str(_("Your registration is cancelled."))


def mark_cancelled(pk, *, only_overdue=False, by_the_site=False):
    """
    Only the change in the database, for who has a larger transaction open: the caller gives
    the result to ``after_change`` when it has ended. None if there was nothing to cancel.

    ``by_the_site`` is for a registration that nobody paid in time. Before, the caller looks
    for the money: see ``apps.events.transfers.close_if_nobody_paid``.
    """
    with transaction.atomic():
        # Locked: a promotion at the same moment must not bring it back.
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if registration.status == "cancelled" or (
            only_overdue and not registration.is_overdue
        ):
            return None
        if by_the_site and (
            not (registration.is_time_over and registration.closes_by_itself)
            # Money can still arrive there.
            or registration.stripe_page
        ):
            return None
        before = copy(registration)
        registration.status = "cancelled"
        registration.closed_by_site_at = timezone.now() if by_the_site else None
        if by_the_site:
            registration.payment_status = "expired"
        registration.save(update_fields=["status", "payment_status", "closed_by_site_at"])
    return before, registration


def after_change(before, after, *, tell=True):
    """Compare a registration as it was with what is stored now, after the commit."""
    cancelled = after.status == "cancelled" != before.status
    if cancelled:
        close_open_checkout(after)

    # Nobody can take a place at an event that is over, and there is nothing to tell.
    if before.event.original.start_date <= timezone.now():
        return
    # First who has lost the place: nothing tries that message again.
    if cancelled and tell:
        try:
            _tell_the_person(after)
        except Exception:
            logger.exception(
                "Failed to announce the cancellation of registration %s", after.pk
            )
    if before.holds_seats and (
        not after.holds_seats
        or after.seats < before.seats
        or after.event.translation_key != before.event.translation_key
    ):
        try:
            promote_from_waitlist(before.event)
        except Exception:
            # The hourly job does it.
            logger.exception("Failed to call who waits for event %s", before.event.pk)
    if before.status == "waitlist" and after.holds_seats:
        announce_promotion(after)
    if before.status == "cancelled" and after.holds_seats:
        _open_again(before, after)


def _open_again(before, after):
    """Staff gave the place back, for example because the money arrived after the closing."""
    if before.payment_status == "paid" == after.payment_status:
        tell_payment_arrived(after)
    elif after.awaits_payment and not after.chose_transfer:
        # Or the old deadline would close it again.
        give_days_again(after)
        tell_to_pay(
            after,
            _(
                "The club has opened your registration for {event} again. You can choose how "
                "to pay."
            ),
            title=_("Your place is back: {event}"),
        )


def _tell_the_person(registration):
    event = registration.event
    if not registration.user:
        with override(registration.guest_language):
            send_registration_email(registration)
        return

    if registration.payment_status == "expired":
        kind = "payment_expired"
        title = _("Payment expired: {event}")
        if registration.closed_by_site_at:
            body = None
        elif registration.chose_transfer:
            body = _(
                "Your bank transfer for {event} was not received in time. "
                "Your registration has been cancelled."
            )
        else:
            body = _(
                "Your payment for {event} was not received in time. "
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
        body=lambda: body.format(event=event.title) if body else closed_note(registration),
        # Where to register again.
        url=(event.url or "") if registration.closed_by_site_at else "",
        recipients=[registration.user],
        channels=["email"],
        content_object=registration,
    )
