"""
Periodic tasks for the events app.
"""

import logging

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.events.models import EventRegistration
from apps.events.transfers import flag_overdue_transfer

logger = logging.getLogger(__name__)


def expire_pending_bank_transfers():
    """
    Flag the registrations whose bank transfer did not arrive in time.

    Staff get one notice for each and decide: nothing is cancelled here.
    Runs every hour, see apps/core/schedules.py.
    """
    overdue = EventRegistration.objects.holding_seats().filter(
        payment_provider="bank_transfer",
        payment_status="pending",
        payment_expires_at__lt=timezone.now(),
    )
    # Only who can decide: the notice links the page of the decision.
    staff = get_user_model().objects.with_perm(
        "events.change_eventregistration",
        backend="django.contrib.auth.backends.ModelBackend",
    )

    count = 0
    for pk in list(overdue.values_list("pk", flat=True)):
        try:
            count += flag_overdue_transfer(pk, staff)
        except Exception:
            # Not marked, so the next run tries again.
            logger.exception("Failed to flag the overdue registration %s", pk)

    if count:
        logger.info("Flagged %d overdue bank transfer(s).", count)
    return count
