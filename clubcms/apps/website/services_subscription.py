"""
Requests to receive the newsletter, and their confirmation.

Whoever subscribes gets one email with a link. Until the button of that page is pressed
the address receives nothing, and after ``KEEP_DAYS`` days the site deletes it.
"""

import logging
from datetime import timedelta

from allauth.core.internal import ratelimit
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import F
from django.db.models.functions import Least
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.http import get_client_ip
from apps.website.functions import NEWSLETTER, is_on
from apps.website.models.jobs import LastRun
from apps.website.models.newsletter import KEEP_DAYS, NewsletterSubscription

logger = logging.getLogger(__name__)

RATE_LIMITS = {
    # What one visitor can send, the same as in the contact form.
    "newsletter_subscribe": "5/h/ip",
    # What one address can receive, whoever asks for it: a stranger must not write to
    # somebody for ever.
    "newsletter_confirmation": "3/d/key,6/30d/key",
}


def within_limit(request, action, key=None):
    """Count one request. Return False if there are too many."""
    usage = ratelimit.consume(
        request, app="website", action=action, key=key, config=RATE_LIMITS
    )
    return usage is not None


def ask_to_confirm(request, email, categories):
    """
    Send the link to confirm to an address, new or not.

    Return False only if the email did not leave. The caller must give the same answer in
    every other case: who is subscribed is private. So who is already subscribed gets the
    email too, and the topics change only with the confirmation.
    """
    if not within_limit(request, "newsletter_confirmation", key=email.lower()):
        return True
    with transaction.atomic():
        # Locked, or the daily job could delete it before it gets the new date.
        locked = NewsletterSubscription.objects.select_for_update()
        subscription, _created = locked.get_or_create(
            email__iexact=email,
            defaults={
                "email": email,
                "is_active": False,
                "ip_address": get_client_ip(request),
            },
        )
        if subscription.confirmed_at is None:
            subscription.confirm_by = timezone.now() + timedelta(days=KEEP_DAYS)
            subscription.save(update_fields=["confirm_by"])
    return _send_link(subscription, categories)


def _send_link(subscription, categories):
    """Sent now and not through the queue, so the visitor knows about a failure."""
    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Club CMS")
    message = EmailMessage(
        subject=_("Confirm your subscription to the newsletter of %(site)s")
        % {"site": site_name},
        body=render_to_string(
            "website/emails/newsletter_confirm.txt",
            {
                "site_name": site_name,
                "confirm_url": subscription.get_confirmation_url(categories),
                "topics": ", ".join(category.name for category in categories),
                "days": KEEP_DAYS,
            },
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[subscription.email],
    )
    try:
        message.send()
    except Exception as error:
        # Not the text of the error: a mail server can repeat the address in its answer.
        logger.error(
            "The email to confirm the newsletter subscription %s was not sent: %s %s",
            subscription.pk,
            type(error).__name__,
            getattr(error, "smtp_code", ""),
        )
        return False
    return True


def delete_unconfirmed():
    """
    Runs every day, see apps/core/schedules.py.

    While the newsletter is off nobody can confirm, so the days do not pass: the job does
    not write down that it ran, and the first run after that moves the dates.
    """
    if not is_on(NEWSLETTER):
        return {"deleted": 0}
    now = timezone.now()
    waiting = NewsletterSubscription.objects.filter(
        confirmed_at=None, confirm_by__isnull=False
    )
    with transaction.atomic():
        pause = LastRun.note("newsletter-addresses")
        if pause:
            # Nobody has more than the full term, also who asked while the job was off.
            limit = now + timedelta(days=KEEP_DAYS)
            waiting.update(confirm_by=Least(F("confirm_by") + pause, limit))
        # The lock waits for who is confirming now, and then leaves that address out.
        expired = waiting.select_for_update().filter(confirm_by__lte=now)
        pks = [subscription.pk for subscription in expired]
        NewsletterSubscription.objects.filter(pk__in=pks).delete()
    count = len(pks)
    logger.info("Newsletter addresses without a confirmation deleted: %s", count)
    return {"deleted": count}
