"""
Delivery of the requests written in the open form, where nobody needs an account.

Every member who can help in the chosen area gets an email of their own, with the contacts
that the person wrote. Nothing of the member goes back: no name on the page, no other
address in the headers. The request stays in the admin for ``KEEP_DAYS`` days, as the
messages of the contact form do.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _, override

from apps.mutual_aid.models import AidRequest
from apps.notifications.services import get_email_language
from apps.website.services_contact import KEEP_DAYS, mail_errors_logged

logger = logging.getLogger(__name__)


def send_to_helpers(aid_request, helpers, page_url):
    """
    Return True if at least one email left. If not, the visitor must know.

    Sent now and not through the queue, for the same reasons as the contact form.
    """
    sent = 0
    what = f"The request for help {aid_request.pk}"
    with mail_errors_logged(what), get_connection() as connection:
        for helper in helpers:
            with mail_errors_logged(what):
                _email_for(helper, aid_request, page_url, connection).send()
                sent += 1
    return sent > 0


def _email_for(helper, aid_request, page_url, connection):
    with override(get_email_language(helper)):
        # Nothing here is written by the visitor: a subject is shown on a locked screen.
        subject = _("Request for help on the road: {issue}").format(
            issue=aid_request.get_issue_type_display()
        )
        body = render_to_string(
            "mutual_aid/emails/aid_request.txt",
            {"aid_request": aid_request, "page_url": page_url},
        )
    return EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[helper.email],
        reply_to=[aid_request.requester_email] if aid_request.requester_email else None,
        # A holiday reply would go to the visitor and show who can help.
        headers={"Auto-Submitted": "auto-generated", "X-Auto-Response-Suppress": "All"},
        connection=connection,
    )


def delete_old_requests():
    """Runs every day, see apps/core/schedules.py."""
    cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted, _details = AidRequest.objects.filter(created_at__lt=cutoff).delete()
    logger.info("Requests for help older than %s days deleted: %s", KEEP_DAYS, deleted)
    return {"deleted": deleted}
