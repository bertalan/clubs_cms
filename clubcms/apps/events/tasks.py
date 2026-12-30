"""
Periodic tasks for the events app.
"""

import logging

from django.utils import timezone

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import tell_staff_about_payment
from apps.events.transfers import flag_overdue_transfer, tell_staff_about_transfer

logger = logging.getLogger(__name__)


def expire_pending_bank_transfers():
    """
    Flag the registrations whose bank transfer did not arrive in time.

    Staff get one notice for each and decide: nothing is cancelled here. The job also
    tells staff what nobody could be told before, about transfers and late payments.
    Runs every hour, see apps/core/schedules.py.
    """
    overdue = EventRegistration.objects.holding_seats().filter(
        payment_provider="bank_transfer",
        payment_status="pending",
        payment_expires_at__lt=timezone.now(),
    )
    count = 0
    for pk in list(overdue.values_list("pk", flat=True)):
        try:
            count += flag_overdue_transfer(pk)
        except Exception:
            # Not marked, so the next run tries again.
            logger.exception("Failed to flag the overdue registration %s", pk)
    if count:
        logger.info("Flagged %d overdue bank transfer(s).", count)

    transfers = (
        EventRegistration.objects.overdue()
        .filter(payment_expires_at__isnull=False)
        .select_related("event")
    )
    for tell, items in [
        (tell_staff_about_transfer, transfers),
        (tell_staff_about_payment, LatePayment.objects.waiting()),
    ]:
        for item in items:
            try:
                tell(item)
            except Exception:
                logger.exception("Failed to tell staff about %s %s", item._meta.label, item.pk)
    return count
