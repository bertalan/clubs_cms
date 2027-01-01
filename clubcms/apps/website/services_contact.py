"""
Delivery of the messages written in the contact form.

A message goes by email to the address in Site Settings. A copy stays in the admin for
``KEEP_DAYS`` days, so a message is not lost if the email does not leave.
"""

import logging
from contextlib import contextmanager
from datetime import timedelta

from allauth.core.internal import ratelimit
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _, override

from apps.website.models.contact import ContactMessage
from apps.website.models.settings import SiteSettings

logger = logging.getLogger(__name__)

# Messages sent from one address. Mistakes in the form do not count.
RATE_LIMITS = {
    "contact_form": "5/h/ip",
    "aid_request": "5/h/ip",
    # From one member to the helpers of the club, one at a time until somebody can come.
    "aid_request_to_member": "10/h/key",
    # From everybody to the members of one area.
    "aid_request_area": "10/h/key",
}

# The contact page tells it to the visitors, and so does the form of roadside help.
KEEP_DAYS = 90


def within_limit(request, action="contact_form", key=None):
    """Count one message, of this visitor or for *key*. Return False if there are too many."""
    usage = ratelimit.consume(request, app="website", action=action, key=key, config=RATE_LIMITS)
    return usage is not None


@contextmanager
def mail_errors_logged(what):
    """If *what* is not sent, a line in the log without personal data, and no exception."""
    try:
        yield
    except Exception as error:
        # Neither the text of the error nor the traceback: a mail server can repeat
        # the addresses and the message in its answer.
        logger.error(
            "%s was not sent: %s %s",
            what,
            type(error).__name__,
            getattr(error, "smtp_code", ""),
        )


def get_recipient(request):
    """Address of the club that receives the messages. If missing, staff must know."""
    site_settings = SiteSettings.for_request(request)
    if not site_settings.inbox:
        logger.error(
            "The contact form is off: site %s has no email in Site Settings, Forms or Contact.",
            site_settings.site_id,
        )
    return site_settings.inbox


def send_contact_message(request, page, data):
    """
    Keep a copy of the cleaned data of a ContactForm and email them to the club.

    Return True if the email left. If not, the visitor must know: the copy is in the
    admin, but nobody was told to look there.
    """
    copy = ContactMessage.objects.create(
        **{name: data[name] for name in ("name", "email", "subject", "message")}
    )
    copy.email_sent = _email_to_the_club(request, page, data)
    copy.save(update_fields=["email_sent"])
    return copy.email_sent


def _email_to_the_club(request, page, data):
    """
    Sent now and not through the queue: the queue would keep a second copy, and the
    visitor would not know about a failure.
    """
    recipient = get_recipient(request)
    if not recipient:
        return False

    # In the language of the club, not of the visitor.
    with override(settings.MEMBER_EMAIL_LANGUAGE):
        subject = f"{_('Contact form')}: {data['subject'] or data['name']}"
        body = render_to_string(
            "website/emails/contact_message.txt", {**data, "page_url": page.full_url}
        )
    email = EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
        reply_to=[data["email"]],
    )
    site_id = SiteSettings.for_request(request).site_id
    with mail_errors_logged(f"A message from the contact form of site {site_id}"):
        email.send()
        return True
    return False


def delete_old_messages():
    """Runs every day, see apps/core/schedules.py."""
    cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted, _details = ContactMessage.objects.filter(created_at__lt=cutoff).delete()
    logger.info("Contact messages older than %s days deleted: %s", KEEP_DAYS, deleted)
    return {"deleted": deleted}
