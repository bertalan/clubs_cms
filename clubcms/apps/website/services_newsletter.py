"""
Newsletter sending service.

A newsletter goes to the active subscribers of its category, or to all of them. The
first run notes who they are in ``NewsletterDelivery``. Every run sends a batch and
notes the outcome of each address; the periodic job goes on with the next batch.
"""

import logging
from time import monotonic

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import override

from apps.notifications.services import get_email_language
from apps.website.models.newsletter import (
    NewsletterDelivery,
    NewsletterSubscription,
    SentNewsletter,
)

logger = logging.getLogger(__name__)


def _deadline():
    """The worker kills a job that is too slow: stop well before."""
    return monotonic() + settings.Q_CLUSTER["timeout"] / 2


def send_newsletter(newsletter_id, sent_by_id=None, deadline=None):
    """
    Send the next batch of a newsletter, and start it if it is not started.

    Nobody gets the same newsletter twice, whether a run is interrupted, two runs
    overlap or the newsletter is sent again. Designed for
    ``django_q.tasks.async_task``; ``sent_by_id`` is the user who asked to send.

    Returns
    -------
    dict
        Addresses ``sent`` and ``failed`` in this run.
    """
    newsletter = _start(newsletter_id, sent_by_id)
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

    logger.info("Newsletter %s, this run: %s", newsletter.pk, outcomes)
    return {"sent": outcomes["sent"], "failed": outcomes["failed"]}


@transaction.atomic
def _start(newsletter_id, sent_by_id):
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
    if newsletter.status == "sending" and newsletter.deliveries.exists():
        return newsletter

    subscriptions = NewsletterSubscription.objects.filter(is_active=True)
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
    if sent_by_id:
        newsletter.sent_by_id = sent_by_id
    newsletter.save(update_fields=["status", "sent_by_id"])
    return newsletter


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

    if not delivery.subscription.is_active:
        return "skipped" if note("skipped", expected="pending") else None

    with get_connection() as connection:
        if not note("sending", expected="pending"):
            return None  # another run took it
        try:
            _send_single(email, delivery.subscription.email, connection)
            outcome = "sent"
        except Exception:
            logger.exception("Newsletter delivery %s failed", delivery.pk)
            outcome = "failed"
        note(outcome, expected="sending")
    return outcome


def _prepare_email(newsletter):
    """The parts of the email that are the same for every address."""
    from apps.website.models.newsletter import NewsletterPage
    from apps.website.render_email import (
        render_newsletter_body_html,
        render_newsletter_body_text,
    )

    base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
    unsubscribe_url = f"{base_url}/newsletter/unsubscribe/"
    page = NewsletterPage.objects.live().first()
    if page and page.url:
        unsubscribe_url = f"{base_url}{page.url}{page.reverse_subpage('unsubscribe')}"

    return {
        "text_body": render_newsletter_body_text(newsletter),
        "context": {
            "subject": newsletter.subject,
            "body_html": render_newsletter_body_html(newsletter, base_url=base_url),
            "site_name": getattr(settings, "WAGTAIL_SITE_NAME", "Club CMS"),
            "base_url": base_url,
            "unsubscribe_url": unsubscribe_url,
        },
    }


def _send_single(email, address, connection):
    """Send a single newsletter email to one subscriber address."""
    context = {**email["context"], "email": address}
    msg = EmailMultiAlternatives(
        subject=context["subject"],
        body=email["text_body"],
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[address],
        connection=connection,
        headers={
            "List-Unsubscribe": f"<{context['unsubscribe_url']}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )
    # Subscribers have no language of their own, unless they have an account too.
    reader = (
        get_user_model()
        .objects.filter(email__iexact=address)
        .select_related("wagtail_userprofile")
        .first()
    )
    with override(get_email_language(reader)):
        html_body = render_to_string("website/emails/newsletter.html", context)
    msg.attach_alternative(html_body, "text/html")
    msg.send(fail_silently=False)


# ── Scheduled sending ──────────────────────────────────────────────────────


def send_scheduled_newsletters():
    """
    Start the newsletters whose date has come and go on with the unfinished ones.

    Runs every 5 minutes, see apps/core/schedules.py.
    """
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
