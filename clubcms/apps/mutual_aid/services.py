"""
Delivery of the requests for help on the road.

The open form needs no account: every member who can help in the chosen area gets an email of
their own, with the contacts that the person wrote. Nothing of the member goes back: no name
on the page, no other address in the headers. A member can also ask one helper: the email is
the same, and a notice tells it to the phone.

Contacts, place and description are only in the request, which stays in the admin for
``KEEP_DAYS`` days, as the messages of the contact form do. The queues have its number.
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
from apps.notifications.models import MEMBER_ASKS_FOR_HELP
from apps.notifications.services import (
    check_user_preference,
    create_notification,
    get_email_language,
    get_unsubscribe_url,
)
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


def queue_request_to_member(aid_request, page):
    """
    Save the request to one helper, who is told at once and not in a digest. Return False if
    nothing leaves, because that helper wants no messages from the site: who asks must know.
    """
    helper = aid_request.helper
    with override(get_email_language(helper)):
        page = page.localized
    url = page.full_url + page.reverse_subpage("aid_request", kwargs={"pk": aid_request.pk})

    wants_email = helper.email and check_user_preference(helper, MEMBER_ASKS_FOR_HELP, "email")
    if wants_email:
        queue_request(aid_request, url)
    else:
        aid_request.save()

    notices = create_notification(
        notification_type=MEMBER_ASKS_FOR_HELP,
        # A phone shows them while it is locked: nothing that the person wrote.
        title=lambda: _subject(aid_request),
        body=lambda: _("Open the request to read who asks, where, and the number to call."),
        url=url,
        recipients=[helper],
        channels=["in_app", "push"],
        content_object=aid_request,
    )
    if notices:
        async_task("apps.notifications.tasks.process_notification_queue")
    has_device = helper.push_subscriptions.filter(is_active=True).exists()
    is_pushed = has_device and any(notice.channel == "push" for notice in notices)
    return bool(wants_email or is_pushed)


def send_to_helpers(pk, page_url):
    """The job of the worker. The staff read in the panel how it ended."""
    # The queue can give a job again. A request that is not waiting any more is not sent
    # twice, and one whose worker stopped stays failed.
    if not AidRequest.objects.filter(pk=pk, emails="pending").update(emails="failed"):
        return
    aid_request = AidRequest.objects.get(pk=pk)
    helpers = [aid_request.helper] if aid_request.helper else helpers_in(aid_request.area)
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


def _subject(aid_request):
    # Nothing here is written by who asks: a subject is shown on a locked screen.
    return _("Request for help on the road: {issue}").format(
        issue=aid_request.get_issue_type_display()
    )


def _email_for(helper, aid_request, page_url, connection):
    # A holiday reply would go to who asks: a visitor must not learn who can help.
    headers = {"Auto-Submitted": "auto-generated", "X-Auto-Response-Suppress": "All"}
    unsubscribe_url = ""
    with override(get_email_language(helper)):
        if aid_request.helper:
            unsubscribe_url = get_unsubscribe_url(helper, MEMBER_ASKS_FOR_HELP)
            headers["List-Unsubscribe"] = f"<{unsubscribe_url}>"
            headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        subject = _subject(aid_request)
        body = render_to_string(
            "mutual_aid/emails/aid_request.txt",
            {
                "aid_request": aid_request,
                "page_url": page_url,
                "unsubscribe_url": unsubscribe_url,
            },
        )
    return EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[helper.email],
        reply_to=[aid_request.requester_email] if aid_request.requester_email else None,
        headers=headers,
        connection=connection,
    )


def delete_old_requests():
    """Runs every day, see apps/core/schedules.py."""
    cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted, _details = AidRequest.objects.filter(created_at__lt=cutoff).delete()
    logger.info("Requests for help older than %s days deleted: %s", KEEP_DAYS, deleted)
    return {"deleted": deleted}
