"""
Newsletter sending service.

A newsletter goes to the subscribers of its category who confirmed, or to all of them. The
first run notes who they are in ``NewsletterDelivery``. Every run sends a batch and
notes the outcome of each address; the periodic job goes on with the next batch.
"""

import logging
from datetime import timedelta
from time import monotonic

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext, override

from apps.core.theming.email import look_of_site
from apps.notifications.services import language_of_address
from apps.website.functions import NEWSLETTER, is_on
from apps.website.models.newsletter import (
    NewsletterDelivery,
    NewsletterSubscription,
    SentNewsletter,
)
from apps.website.models.settings import club_name
from apps.website.render_email import has_something_to_read

logger = logging.getLogger(__name__)


def _deadline():
    """The worker kills a job that is too slow: stop well before."""
    return monotonic() + settings.Q_CLUSTER["timeout"] / 2


def send_newsletter(newsletter_id, sent_by_id=None, deadline=None, requested_at=None):
    """
    Send the next batch of a newsletter, and start it if it is not started.

    Nobody gets the same newsletter twice, whether a run is interrupted, two runs
    overlap or the newsletter is sent again. Designed for
    ``django_q.tasks.async_task``; ``sent_by_id`` is the user who asked to send and
    ``requested_at`` the moment, because a job can wait for days in the queue.

    Returns
    -------
    dict
        Addresses ``sent`` and ``failed`` in this run.
    """
    if not is_on(NEWSLETTER):
        logger.info("Newsletter %s not sent: the newsletter is off", newsletter_id)
        return {"sent": 0, "failed": 0}
    newsletter = _start(newsletter_id, sent_by_id, requested_at)
    if newsletter is None:
        return {"sent": 0, "failed": 0}

    # An error in the content must stop here, before any address is used up.
    email = _prepare_email(newsletter)
    pending = newsletter.deliveries.filter(status="pending").select_related(
        "subscription"
    )
    outcomes = {"sent": 0, "failed": 0, "skipped": 0}

    deadline = deadline or _deadline()
    while monotonic() < deadline:
        delivery = pending.first()
        if delivery is None:
            _finish(newsletter)
            break
        try:
            outcome = _deliver(delivery, email)
        except Exception:
            # Usually the mail server does not answer. The address is still pending.
            logger.exception("Newsletter %s interrupted", newsletter.pk)
            break
        if outcome:
            outcomes[outcome] += 1
            SentNewsletter.objects.filter(pk=newsletter.pk).update(
                progress_at=timezone.now()
            )

    logger.info("Newsletter %s, this run: %s", newsletter.pk, outcomes)
    return {"sent": outcomes["sent"], "failed": outcomes["failed"]}


@transaction.atomic
def _start(newsletter_id, sent_by_id, requested_at):
    """Note the recipients. Returns the newsletter, or None if there is nothing to send."""
    newsletter = (
        SentNewsletter.objects.select_for_update().filter(pk=newsletter_id).first()
    )
    if newsletter is None:
        logger.error("Newsletter %s not found", newsletter_id)
        return None
    if newsletter.status == "sent":
        logger.warning("Newsletter %s already sent, skipping", newsletter_id)
        return None
    if _stopped_by_age(newsletter, requested_at):
        return None
    if not has_something_to_read(newsletter):
        # Back to draft, or the periodic job finds it again every 5 minutes.
        _stop(newsletter, "draft")
        logger.warning("Newsletter %s not sent: no text and no picture", newsletter.pk)
        return None
    if newsletter.status == "sending" and newsletter.deliveries.exists():
        return newsletter

    subscriptions = NewsletterSubscription.objects.receiving()
    if newsletter.category:
        subscriptions = subscriptions.filter(categories=newsletter.category)
    # Sent a second time, a newsletter goes only to those who did not get it.
    NewsletterDelivery.objects.bulk_create(
        [
            NewsletterDelivery(newsletter=newsletter, subscription=subscription)
            for subscription in subscriptions
        ],
        batch_size=500,
        ignore_conflicts=True,
    )
    newsletter.status = "sending"
    newsletter.progress_at = timezone.now()
    if sent_by_id:
        newsletter.sent_by_id = sent_by_id
    newsletter.save(update_fields=["status", "progress_at", "sent_by_id"])
    return newsletter


def _stop(newsletter, status):
    """Also halfway: the addresses that have it already still count."""
    newsletter.status = status
    newsletter.recipient_count = newsletter.deliveries.filter(status="sent").count()
    newsletter.save(update_fields=["status", "recipient_count"])


def _stopped_by_age(newsletter, requested_at):
    """
    Stop a newsletter that waited longer than NOTIFICATION_MAX_AGE_HOURS.

    One that is being sent ages from the last address with an outcome. So a long list
    can take days, and an interruption counts the same before and after the start. The
    addresses that are left keep waiting: if staff send it again, only they get it.
    """
    cutoff = timezone.now() - timedelta(hours=settings.NOTIFICATION_MAX_AGE_HOURS)
    if newsletter.status == "sending":
        waiting_since = newsletter.progress_at
    elif newsletter.status == "scheduled":
        waiting_since = requested_at or newsletter.scheduled_at
    else:
        waiting_since = requested_at
    # A job queued by an earlier version does not have the moment of the request.
    if (waiting_since or newsletter.created_at) >= cutoff:
        return False

    if (
        newsletter.status == "scheduled"
        and newsletter.scheduled_at
        and newsletter.scheduled_at >= cutoff
    ):
        logger.warning(
            "Newsletter %s: an old job was dropped, the date chosen later stays",
            newsletter.pk,
        )
        return True

    _stop(newsletter, "expired")
    logger.warning(
        "Newsletter %s stopped, it waited longer than %s hours: %s addresses have it",
        newsletter.pk,
        settings.NOTIFICATION_MAX_AGE_HOURS,
        newsletter.recipient_count,
    )
    return True


def _finish(newsletter):
    SentNewsletter.objects.filter(pk=newsletter.pk).update(
        status="sent",
        sent_at=newsletter.sent_at or timezone.now(),
        recipient_count=newsletter.deliveries.filter(status="sent").count(),
    )


def _deliver(delivery, email):
    """
    Send to one address and note the outcome, which is also returned.

    The row leaves ``pending`` before the email leaves. So if the worker stops now,
    the address may miss this newsletter but never gets it twice.
    """

    def note(outcome, expected):
        return NewsletterDelivery.objects.filter(
            pk=delivery.pk, status=expected
        ).update(status=outcome)

    if not delivery.subscription.receives:
        return "skipped" if note("skipped", expected="pending") else None

    with get_connection() as connection:
        if not note("sending", expected="pending"):
            return None  # another run took it
        try:
            _send_single(email, delivery.subscription, connection)
            outcome = "sent"
        except Exception:
            logger.exception("Newsletter delivery %s failed", delivery.pk)
            outcome = "failed"
        note(outcome, expected="sending")
    return outcome


def _prepare_email(newsletter):
    """The parts of the email that are the same for every address."""
    from apps.website.render_email import (
        render_newsletter_body_html,
        render_newsletter_body_text,
    )

    look = look_of_site()
    return {
        "text_body": render_newsletter_body_text(newsletter),
        "context": {
            "subject": newsletter.subject,
            "look": look,
            "body_html": render_newsletter_body_html(newsletter, look=look),
            "site_name": club_name(),
        },
    }


def _send_single(email, subscription, connection):
    """Send a single newsletter email to one subscriber."""
    with override(language_of_address(subscription.email)):
        unsubscribe_url = subscription.get_unsubscribe_url()
        unsubscribe = gettext("Unsubscribe from this newsletter")
        html_body = render_to_string(
            "website/emails/newsletter.html",
            {
                **email["context"],
                "email": subscription.email,
                "unsubscribe_url": unsubscribe_url,
            },
        )
    msg = EmailMultiAlternatives(
        subject=email["context"]["subject"],
        body=f"{email['text_body']}\n\n{unsubscribe}: {unsubscribe_url}",
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[subscription.email],
        connection=connection,
        headers={
            "List-Unsubscribe": f"<{unsubscribe_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )
    msg.attach_alternative(html_body, "text/html")
    msg.send(fail_silently=False)


# ── Scheduled sending ──────────────────────────────────────────────────────


def send_scheduled_newsletters():
    """
    Start the newsletters whose date has come and go on with the unfinished ones.

    Runs every 5 minutes, see apps/core/schedules.py.
    """
    if not is_on(NEWSLETTER):
        return {"dispatched": 0}
    due = SentNewsletter.objects.filter(
        Q(status="scheduled", scheduled_at__lte=timezone.now()) | Q(status="sending")
    ).order_by("pk")
    deadline = _deadline()
    count = 0
    for newsletter in due:
        if monotonic() >= deadline:
            break
        try:
            send_newsletter(newsletter.pk, deadline=deadline)
            count += 1
        except Exception:
            logger.exception("Newsletter %s could not be sent", newsletter.pk)
    return {"dispatched": count}
