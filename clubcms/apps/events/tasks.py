"""
Periodic tasks for the events app.
"""

import logging

from django.db.models import Q
from django.utils import timezone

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

    Staff get one notice for each and decide: nothing is cancelled here. The job also asks
    PayPal again about the payments in doubt, and tells staff what nobody could be told
    before. Runs every hour, see apps/core/schedules.py.
    """
    # First: a payment that has arrived is not overdue.
    for late in LatePayment.objects.waiting().filter(reason="unverified"):
        _try(ask_paypal_again, late, "Failed to ask PayPal about %s %s")

    try:
        give_missing_deadlines()
    except Exception:
        logger.exception("Failed to give the missing deadlines")

    overdue = EventRegistration.objects.holding_seats().filter(
        Q(payment_provider="bank_transfer") | Q(payment_amount__gt=0),
        payment_status="pending",
        payment_expires_at__lt=timezone.now(),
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
    for tell, items in [
        (tell_staff_about_overdue, unpaid),
        (tell_staff_about_payment, LatePayment.objects.waiting()),
    ]:
        for item in items:
            _try(tell, item, "Failed to tell staff about %s %s")
    return count


def _try(action, item, failure):
    """One item that fails must not stop the others: the next run tries again."""
    try:
        action(item)
    except Exception:
        logger.exception(failure, item._meta.label, item.pk)
