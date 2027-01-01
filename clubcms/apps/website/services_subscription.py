"""
Requests to receive the newsletter, and their confirmation, and requests to leave it.

Whoever subscribes gets one email with a link. Until the button of that page is pressed
the address receives nothing, and after ``KEEP_DAYS`` days the site deletes it. The form to
leave works in the same way, because anybody can write the address of somebody else. Who left
receives nothing, and the address goes away after ``LEFT_MONTHS`` months.
"""

import logging
from datetime import timedelta

from allauth.account.models import EmailAddress
from allauth.core.internal import ratelimit
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import F
from django.db.models.functions import Least
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import get_language, override
from django.utils.translation import gettext as _
from django_q.tasks import async_task

from apps.core.http import get_client_ip
from apps.core.retention import add_months, forget_titles
from apps.notifications.services import language_of_address
from apps.website.functions import NEWSLETTER, is_on
from apps.website.models.jobs import LastRun
from apps.website.models.newsletter import KEEP_DAYS, LEFT_MONTHS, NewsletterSubscription
from apps.website.models.settings import club_name
from apps.website.services_contact import mail_errors_logged

logger = logging.getLogger(__name__)

RATE_LIMITS = {
    # What one visitor can send, the same as in the contact form.
    "newsletter_subscribe": "5/h/ip",
    # What one address can receive, whoever asks for it: a stranger must not write to
    # somebody for ever.
    "newsletter_confirmation": "3/d/key,6/30d/key",
    # The same two limits for the form to leave, with a count of their own.
    "newsletter_unsubscribe": "5/h/ip",
    "newsletter_link_to_leave": "3/d/key,6/30d/key",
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
        subscription = _locked(request, email)
        if subscription.confirmed_at is None:
            subscription.confirm_by = timezone.now() + timedelta(days=KEEP_DAYS)
            subscription.save(update_fields=["confirm_by"])
    return _send_link(request, subscription, categories)


def _locked(request, email):
    """The row of an address, or a new one. The daily job cannot delete it meanwhile."""
    subscription, _created = NewsletterSubscription.objects.select_for_update().get_or_create(
        email__iexact=email,
        defaults={
            "email": email,
            "is_active": False,
            "ip_address": get_client_ip(request),
        },
    )
    return subscription


def next_step():
    """What the page answers after ``ask_to_confirm``."""
    if settings.DEMO_SITE:
        return _(
            "This is a demo: it sends no emails, so nobody can confirm a subscription here."
        )
    return _(
        "Almost done: open the email that we send you and follow the link. Until you "
        "confirm, you receive no newsletter. If the email does not arrive, look in the "
        "spam folder or try again tomorrow."
    )


def not_sent():
    return _(
        "The email to confirm was not sent because of a problem on our side. Please try "
        "again later."
    )


def ask_to_leave(request, email):
    """
    Send the link to leave, if the address receives the newsletter.

    The caller must give the same answer for every address: who is subscribed is private.
    For this reason the worker sends the email, and a job starts also when there is nobody
    to write to: the time of the answer is the same too.
    """
    if not within_limit(request, "newsletter_link_to_leave", key=email.lower()):
        return
    subscription = NewsletterSubscription.objects.filter(is_active=True, email__iexact=email)
    pk = subscription.values_list("pk", flat=True).first()
    async_task(f"{__name__}.send_link_to_leave", pk, get_language())


def send_link_to_leave(pk, language):
    """The job of the worker. Without a subscription it does nothing."""
    subscription = NewsletterSubscription.objects.filter(pk=pk, is_active=True).first()
    if subscription is None:
        return
    language = language_of_address(subscription.email, language)
    with override(language), mail_errors_logged("The link to leave the newsletter"):
        site_name = club_name()
        EmailMessage(
            subject=_("Unsubscribe from the newsletter of %(site)s") % {"site": site_name},
            body=render_to_string(
                "website/emails/newsletter_leave.txt",
                {"site_name": site_name, "url": subscription.get_unsubscribe_url()},
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[subscription.email],
            headers={"Auto-Submitted": "auto-generated"},
        ).send()


def next_step_to_leave():
    """What the page answers after ``ask_to_leave``."""
    if settings.DEMO_SITE:
        return _("This is a demo: it sends no emails, so nobody can unsubscribe here.")
    return _(
        "If this address receives our newsletter, an email arrives within a few minutes: "
        "open it and follow the link to unsubscribe. Until then nothing changes. After a few "
        "requests for the same address we send no more for a while. If no email arrives, "
        "look in the spam folder, or use the link at the end of any newsletter."
    )


def has_verified_address(user):
    """Only then the address certainly belongs to who is signed in."""
    return EmailAddress.objects.filter(
        user_id=user.pk, email__iexact=user.email, verified=True
    ).exists()


def is_subscribed(user):
    """
    What the box of the account shows. An address that is not verified counts as not
    subscribed: it can belong to somebody else, and who is subscribed is private.
    """
    subscribed = NewsletterSubscription.objects.receiving().filter(email__iexact=user.email)
    return has_verified_address(user) and subscribed.exists()


def subscribe_account(request, user):
    """
    The link of the sign-up already proved a verified address: no second confirmation.
    Return False only if the email to confirm another address did not leave.
    """
    if not has_verified_address(user):
        return ask_to_confirm(request, user.email, [])
    with transaction.atomic():
        _locked(request, user.email).confirm([])
    return True


def unsubscribe_account(user):
    if has_verified_address(user):
        NewsletterSubscription.unsubscribe(email__iexact=user.email)


def _send_link(request, subscription, categories):
    """Sent now and not through the queue, so the visitor knows about a failure."""
    site_name = club_name(request)
    with override(language_of_address(subscription.email, get_language())):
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


def clean_addresses():
    """Runs every day, see apps/core/schedules.py."""
    return {"deleted": delete_who_left() + delete_unconfirmed()["deleted"]}


def delete_who_left():
    """Also while the newsletter is off: these people wait for nothing."""
    first_day_kept = add_months(timezone.localdate(), -LEFT_MONTHS)
    with transaction.atomic():
        count = _delete(
            NewsletterSubscription.objects.filter(
                is_active=False, unsubscribed_at__date__lt=first_day_kept
            )
        )
    logger.info("Newsletter addresses of people who left deleted: %s", count)
    return count


def _delete(subscriptions):
    """
    Delete these addresses, also from the titles in the history of the admin. Returns how many.

    The lock waits for who is confirming now, and then leaves that address out.
    """
    pks = [subscription.pk for subscription in subscriptions.select_for_update()]
    rows = NewsletterSubscription.objects.filter(pk__in=pks)
    forget_titles(rows)
    rows.delete()
    return len(pks)


def delete_unconfirmed():
    """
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
        count = _delete(waiting.filter(confirm_by__lte=now))
    logger.info("Newsletter addresses without a confirmation deleted: %s", count)
    return {"deleted": count}
