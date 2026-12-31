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
from django_q.tasks import async_task

from apps.mutual_aid.areas import helpers_in
from apps.mutual_aid.models import AidRequest
from apps.notifications.services import get_email_language
from apps.website.services_contact import KEEP_DAYS, mail_errors_logged

logger = logging.getLogger(__name__)

# For all the emails of one request: a big area with a slow mail server.
SEND_SECONDS = 10 * 60


def queue_request(aid_request, page_url):
    """
    Save the request and leave the emails to the worker. If the page sent them, the time of
    its answer would tell the visitor how many members are in the area.
    """
    aid_request.emails = "pending"
    aid_request.save()
    # The queue keeps only the number of the request: the text and the contacts stay in one
    # place, where the daily job deletes them.
    async_task(
        "apps.mutual_aid.services.send_to_helpers", aid_request.pk, page_url,
        timeout=SEND_SECONDS, ack_failure=True,
    )  # fmt: skip


def send_to_helpers(pk, page_url):
    """The job of the worker. The staff read in the panel how it ended."""
    # The queue can give a job again. A request that is not waiting any more is not sent
    # twice, and one whose worker stopped stays failed.
    if not AidRequest.objects.filter(pk=pk, emails="pending").update(emails="failed"):
        return
    aid_request = AidRequest.objects.get(pk=pk)
    helpers = helpers_in(aid_request.area)
    sent = 0
    what = f"The request for help {pk}"
    with mail_errors_logged(what), get_connection() as connection:
        for helper in helpers:
            with mail_errors_logged(what):
                _email_for(helper, aid_request, page_url, connection).send()
                sent += 1
    if sent:
        state = "sent" if sent == len(helpers) else "partial"
        AidRequest.objects.filter(pk=pk).update(emails=state)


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
