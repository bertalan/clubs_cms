"""
Periodic tasks for the events app.
"""

import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from django_q.tasks import async_task

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import (
    ask_paypal_again,
    check_stripe_session,
    find_paid_order,
    tell_staff_about_payment,
)
from apps.events.transfers import (
    close_if_nobody_paid,
    flag_overdue_payment,
    give_missing_deadlines,
    tell_staff_about_overdue,
)

logger = logging.getLogger(__name__)


def expire_pending_bank_transfers():
    """
    Look for the registrations that nobody paid in time, by bank transfer or in another way.

    Who chose a bank transfer keeps the place: staff get one notice for each and decide. The
    others are closed, see ``close_unpaid``. The job also tells staff what nobody could be told
    before, and has the providers asked about the payments that are open or in doubt. Runs
    every hour, see apps/core/schedules.py.
    """
    now = timezone.now()
    try:
        give_missing_deadlines()
    except Exception:
        logger.exception("Failed to give the missing deadlines")

    yesterday = now - timedelta(days=1)
    card_payments = EventRegistration.objects.with_stripe_page().ending_since(yesterday)
    overdue = (
        EventRegistration.objects.holding_seats()
        .filter(
            Q(payment_provider="bank_transfer") | Q(payment_amount__gt=0),
            payment_status="pending",
            payment_expires_at__lt=now,
        )
        # Perhaps they are paid: Stripe is asked first, but does not stop the time.
        .exclude(pk__in=card_payments, payment_expires_at__gt=yesterday)
    )
    count = 0
    for pk in list(overdue.values_list("pk", flat=True)):
        try:
            count += flag_overdue_payment(pk)
        except Exception:
            # Not marked, so the next run tries again.
            logger.exception("Failed to flag the overdue registration %s", pk)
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

    # A provider can be slow, and the worker stops a task after a minute: one task for each.
    for late in LatePayment.objects.to_ask():
        async_task("apps.events.tasks.ask_about_paypal_order", late.pk)
    late = EventRegistration.objects.after_the_deadline().select_related("event")
    to_close = [registration.pk for registration in late if registration.is_to_close]
    for pk in to_close:
        async_task("apps.events.tasks.close_unpaid", pk)
    for registration in card_payments.exclude(pk__in=to_close):
        async_task("apps.events.tasks.ask_about_stripe_page", registration.pk)
    paid_orders = EventRegistration.objects.with_money_of_paypal().ending_since(yesterday)
    for registration in paid_orders.exclude(pk__in=to_close):
        async_task("apps.events.tasks.ask_about_paid_order", registration.pk)
    return count


# One question of the hourly job each. They never fail, or the worker would repeat them.


def close_unpaid(pk):
    registration = EventRegistration.objects.after_the_deadline().filter(pk=pk).first()
    if registration and registration.is_to_close and not registration.payment_question:
        _try(close_if_nobody_paid, registration, "Failed to close the unpaid %s %s")


def ask_about_paypal_order(pk):
    late = LatePayment.objects.to_ask().filter(pk=pk).first()
    if late:
        _try(ask_paypal_again, late, "Failed to ask PayPal about %s %s")


def ask_about_stripe_page(pk):
    registration = EventRegistration.objects.with_stripe_page().filter(pk=pk).first()
    # If the person paid too little there, staff already have it.
    if registration and not registration.payment_question:
        _try(_ask_stripe, registration, "Failed to ask Stripe about %s %s")


def ask_about_paid_order(pk):
    registration = EventRegistration.objects.with_money_of_paypal().filter(pk=pk).first()
    if registration and not registration.payment_question:
        _try(find_paid_order, registration, "Failed to ask PayPal about %s %s")


def _ask_stripe(registration):
    if check_stripe_session(registration) == "unpaid" and flag_overdue_payment(registration.pk):
        tell_staff_about_overdue(registration)


def _try(action, item, failure):
    """One item that fails must not stop the others: the next run tries again."""
    try:
        action(item)
    except Exception:
        logger.exception(failure, item._meta.label, item.pk)
