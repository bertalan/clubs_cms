"""
Payments that did not arrive in time: a bank transfer, or nobody finished paying.

Who chose a bank transfer keeps the place: it may be on its way. The hourly job marks the
registration as expired and tells staff, who decide on a page of the admin.

The others lose the place, if the site is certain: see apps/events/closing.py. The site asks the
provider first, if the person had opened a payment, and closes the registration only when no money
can arrive any more.
"""

from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from apps.events import ledger
from apps.events.cancellations import cancel_registration
from apps.events.closing import (
    is_set_by_staff,
    is_to_tell,
    note_for_staff,
    why_staff_decide,
    without_a_word,
)
from apps.events.models import EventRegistration
from apps.events.payment import (
    ask_about_other_payments,
    close_open_checkout,
    end_open_payment,
    give_deadline,
    payment_settings_of,
    report_to_staff,
    tell_payment_arrived,
    tell_to_pay,
)
from apps.events.staff import tell_staff


# What the person reads, by the reason why staff decide. Who has paid something must not read that
# nothing has arrived.
STILL_TO_PAY = {
    "": _("Your registration for {event} is not paid yet."),
    "money": _(
        "The club has received {amount} € of {price} € for your registration for {event}. To pay "
        "the rest, write to the club: it will tell you how."
    ),
    "changed": _(
        "The payment of your registration for {event} is not complete. If you have already paid, "
        "write to the club before you pay again."
    ),
}


def who_has_to_hear():
    """
    The registrations to pay whose person does not know until when.

    Those without a deadline: staff have added them, or have set the payment back to pending, the
    event has moved, or the site had no way to pay. And those whose message has not left.
    """
    to_pay = (
        EventRegistration.objects.holding_seats()
        .ending_since(timezone.now())
        .filter(payment_status="pending", payment_amount__gt=0)
        .select_related("event", "user", "told_with")
    )
    return [registration for registration in to_pay if is_to_tell(registration)]


def tell_until_when(registration):
    """
    Give the days to pay, from now, and tell the person.

    If the message does not leave, the next run tries again and the days start again. But the
    deadline stays as it was, or it would never come.
    """
    before = registration.payment_expires_at
    if not is_set_by_staff(registration):
        registration.payment_expires_at = None
        give_deadline(registration, payment_settings_of(registration.event))
        if before:
            registration.payment_expires_at = max(before, registration.payment_expires_at)
    has_left = not without_a_word(registration) and tell_to_pay(
        registration,
        STILL_TO_PAY.get(why_staff_decide(registration), STILL_TO_PAY[""]),
        title=_("Still to pay: {event}"),
        amount=registration.real_amount,
        at_once=True,
    )
    if has_left or not before:
        # Only if nothing has changed while the message was leaving.
        EventRegistration.objects.filter(
            pk=registration.pk, payment_status="pending", payment_expires_at=before
        ).update(
            payment_expires_at=registration.payment_expires_at,
            told_expires_at=registration.payment_expires_at if has_left else None,
            told_with=registration.told_with if has_left else None,
        )


def close_if_nobody_paid(registration):
    """
    The time to pay is over: close the registration and free the place. Returns if it did.

    If the person had opened a payment the provider is asked first. Without an answer the next
    run tries again, and after a day staff decide. They decide at once if the site is not
    certain, see apps/events/closing.py.
    """
    outcome = end_open_payment(registration)
    if outcome == "unpaid" and cancel_registration(registration.pk, by_the_site=True):
        return True
    too_long = registration.payment_expires_at + timedelta(days=1) < timezone.now()
    if outcome == "unpaid" or (outcome == "unknown" and too_long):
        if flag_overdue_payment(registration.pk, instead_of_closing=True):
            tell_staff_about_overdue(registration)
    return False


def flag_overdue_payment(pk, *, instead_of_closing=False):
    """
    Mark an unpaid registration as expired, so staff decide. Returns if it did.

    One that the site closes only if the caller says so: see ``close_if_nobody_paid``.
    """
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if (
            not (registration.awaits_transfer or registration.awaits_payment)
            or (registration.closes_by_itself and not instead_of_closing)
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
            "Somebody registered for {event} and had to pay by {date}. {why} The registration "
            "keeps its places until you decide: mark the payment as received or cancel the "
            "registration."
        )
    tell_staff(
        registration,
        title=lambda: title.format(event=event.title),
        body=lambda: body.format(
            ref=registration.payment_reference or "-",
            event=event.title,
            date=date_format(timezone.localtime(registration.payment_expires_at)),
            why=note_for_staff(registration),
        ),
        url=reverse("events_transfer_decision", args=[registration.pk]),
        since=registration.payment_expires_at,
    )


def mark_payment_received(pk, *, rest=None):
    """
    Set the registration to paid. Returns False if nobody has to decide about it.

    ``rest`` is for a transfer of what was missing: the club had a part of the price, for
    example by card, and that counts too. False if something else is missing by now.

    Also if the person tried to pay by card after the deadline and did not finish. Who
    never chose a transfer has paid outside the site, for example in cash: then the book
    gets only what was missing.
    """
    with transaction.atomic():
        registration = EventRegistration.objects.select_for_update().get(pk=pk)
        if not (registration.awaits_transfer or registration.is_overdue):
            return False
        if rest is not None and rest != ledger.rest_of(registration):
            return False
        close_open_checkout(registration)
        registration.payment_status = "paid"
        registration.payment_provider = "bank_transfer" if registration.chose_transfer else ""
        registration.paid_on = timezone.localdate()
        others = []
        if rest is not None:
            part = registration.late_payments.waiting().filter(reason="too_little")
            part.update(decision="kept", decided_at=timezone.now())
            ledger.paid_by_hand(registration)
        elif registration.chose_transfer:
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
