"""
Periodic tasks for the events app.
"""

import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from django_q.tasks import async_task

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import ask_paypal_again, tell_staff_about_payment
from apps.events.transfers import (
    flag_overdue_payment,
    give_missing_deadlines,
    tell_staff_about_overdue,
)

logger = logging.getLogger(__name__)


def expire_pending_bank_transfers():
    """
    Flag the registrations that nobody paid in time, by bank transfer or in another way.

    Staff get one notice for each and decide: nothing is cancelled here. The job also tells
    staff what nobody could be told before, and has PayPal asked again about the payments in
    doubt. Runs every hour, see apps/core/schedules.py.
    """
    now = timezone.now()
    try:
        give_missing_deadlines()
    except Exception:
        logger.exception("Failed to give the missing deadlines")

    overdue = EventRegistration.objects.holding_seats().filter(
        Q(payment_provider="bank_transfer") | Q(payment_amount__gt=0),
        payment_status="pending",
        payment_expires_at__lt=now,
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
        .filter(payment_expires_at__isnull=False)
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
    for late in doubts:
        async_task("apps.events.tasks.ask_about_paypal_order", late.pk)
    return count


def ask_about_paypal_order(pk):
    """One question of the hourly job. It never fails, or the worker would repeat it."""
    late = LatePayment.objects.waiting().filter(pk=pk, reason="unverified").first()
    if late:
        _try(ask_paypal_again, late, "Failed to ask PayPal about %s %s")


def _try(action, item, failure):
    """One item that fails must not stop the others: the next run tries again."""
    try:
        action(item)
    except Exception:
        logger.exception(failure, item._meta.label, item.pk)
