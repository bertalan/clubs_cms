"""
Periodic tasks for the events app.
"""

import logging
from datetime import timedelta

from django.utils import timezone
from django_q.tasks import async_task

from apps.events.closing import is_to_tell
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import (
    ask_paypal_again,
    check_stripe_session,
    find_paid_order,
    is_online,
    tell_staff_about_payment,
)
from apps.events.transfers import (
    close_if_nobody_paid,
    flag_overdue_payment,
    tell_staff_about_overdue,
    tell_until_when,
    who_has_to_hear,
)
from apps.events.utils import one_per_event, promote_from_waitlist
from apps.website.models.pages import EventDetailPage

logger = logging.getLogger(__name__)


def expire_pending_bank_transfers():
    """
    Look for the registrations that nobody paid in time, by bank transfer or in another way.

    Who chose a bank transfer keeps the place: staff get one notice for each and decide. The
    others are closed if the site is certain, see ``close_unpaid``. The job also tells staff what
    nobody could be told before, has the providers asked about the payments that are open or in
    doubt, writes to who does not know until when to pay and gives the free places to who waits.
    Runs every hour, see apps/core/schedules.py.
    """
    now = timezone.now()
    count, to_close = 0, []
    for registration in EventRegistration.objects.after_the_deadline().select_related("event"):
        if registration.chose_transfer and not registration.stripe_page:
            try:
                count += flag_overdue_payment(registration.pk)
            except Exception:
                # Not marked, so the next run tries again.
                logger.exception("Failed to flag the overdue registration %s", registration.pk)
        elif registration.is_time_over:
            to_close.append(registration.pk)
    if count:
        logger.info("Flagged %d overdue payment(s).", count)

    unpaid = (
        EventRegistration.objects.overdue()
        .filter(payment_expires_at__lt=now)
        .select_related("event")
    )
    doubts = LatePayment.objects.waiting().filter(reason="unverified")
    # PayPal is asked first: staff hear only about the doubts that last.
    new_doubts = doubts.filter(received_at__gt=now - timedelta(hours=1))
    for tell, items in [
        (tell_staff_about_overdue, unpaid),
        (tell_staff_about_payment, LatePayment.objects.waiting().exclude(pk__in=new_doubts)),
    ]:
        for item in items:
            _try(tell, item, "Failed to tell staff about %s %s")

    # A provider or a mail server can be slow, and the worker stops a task after a minute: one
    # task for each.
    for late in LatePayment.objects.to_ask():
        async_task("apps.events.tasks.ask_about_paypal_order", late.pk)
    for pk in to_close:
        async_task("apps.events.tasks.close_unpaid", pk)
    yesterday = now - timedelta(days=1)
    card_payments = EventRegistration.objects.with_stripe_page().ending_since(yesterday)
    for registration in card_payments.exclude(pk__in=to_close):
        async_task("apps.events.tasks.ask_about_stripe_page", registration.pk)
    paid_orders = EventRegistration.objects.with_money_of_paypal().ending_since(yesterday)
    for registration in paid_orders.exclude(pk__in=to_close):
        async_task("apps.events.tasks.ask_about_paid_order", registration.pk)
    for registration in who_has_to_hear():
        async_task("apps.events.tasks.tell_who_has_to_pay", registration.pk)
    waiting = EventRegistration.objects.ending_since(now).filter(status="waitlist")
    events = EventDetailPage.objects.filter(
        translation_key__in=waiting.values("event__translation_key")
    )
    for event in one_per_event(events):
        async_task("apps.events.tasks.call_who_waits", event.pk)
    return count


# One thing of the hourly job each. They never fail, or the worker would repeat them.


def close_unpaid(pk):
    registration = EventRegistration.objects.after_the_deadline().filter(pk=pk).first()
    if registration and registration.is_time_over and not registration.payment_question:
        _try(close_if_nobody_paid, registration, "Failed to close the unpaid %s %s")


def tell_who_has_to_pay(pk):
    registration = EventRegistration.objects.filter(pk=pk).first()
    if registration and is_to_tell(registration):
        _try(tell_until_when, registration, "Failed to tell until when to pay for %s %s")


def call_who_waits(pk):
    """The places that nobody has got, for example because the worker stopped in between."""
    event = EventDetailPage.objects.filter(pk=pk).first()
    if event and event.original.start_date > timezone.now() and is_online(event):
        _try(promote_from_waitlist, event, "Failed to call who waits for %s %s")


def ask_about_paypal_order(pk):
    late = LatePayment.objects.to_ask().filter(pk=pk).first()
    if late:
        _try(ask_paypal_again, late, "Failed to ask PayPal about %s %s")


def ask_about_stripe_page(pk):
    registration = EventRegistration.objects.with_stripe_page().filter(pk=pk).first()
    # If the person paid too little there, staff already have it.
    if registration and not registration.payment_question:
        _try(check_stripe_session, registration, "Failed to ask Stripe about %s %s")


def ask_about_paid_order(pk):
    registration = EventRegistration.objects.with_money_of_paypal().filter(pk=pk).first()
    if registration and not registration.payment_question:
        _try(find_paid_order, registration, "Failed to ask PayPal about %s %s")


def _try(action, item, failure):
    """One item that fails must not stop the others: the next run tries again."""
    try:
        action(item)
    except Exception:
        logger.exception(failure, item._meta.label, item.pk)
