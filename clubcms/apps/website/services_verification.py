"""The register of the card checks made by the partners."""

import logging
from datetime import timedelta

from django.utils import timezone

from apps.website.models.verification import VerificationLog

logger = logging.getLogger(__name__)

# The same as the messages of the contact form.
KEEP_DAYS = 90


def delete_old_checks():
    """Runs every day, see apps/core/schedules.py."""
    cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted, _details = VerificationLog.objects.filter(created_at__lt=cutoff).delete()
    logger.info("Card checks older than %s days deleted: %s", KEEP_DAYS, deleted)
    return {"deleted": deleted}
