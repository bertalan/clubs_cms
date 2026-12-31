"""
The email that asks the helpers if they also accept requests from people who are not members.

It leaves once for each person who offered help before the site had this question
(``ClubUser.aid_question_due``); who starts later finds it on the page. The email changes
nothing: the answer is a button of that page, after the login, and no answer means no.
"""

import logging
from time import monotonic

from allauth.account.models import EmailAddress
from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db.models import Exists, OuterRef
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override
from django_q.tasks import async_task
from wagtail.models import Site

from apps.mutual_aid.areas import helpers_today
from apps.mutual_aid.models import MutualAidPage
from apps.notifications.services import get_email_language
from apps.website.functions import MUTUAL_AID, is_on
from apps.website.models import SiteSettings
from apps.website.models.settings import club_name
from apps.website.services_contact import mail_errors_logged

logger = logging.getLogger(__name__)

# Emails of one job. The next group is another job, so that the others are not kept waiting.
GROUP = 20


def ask_helpers():
    """Runs every day, see apps/core/schedules.py. With nobody left to ask it does nothing."""
    # The worker kills a job that is too slow.
    deadline = monotonic() + settings.Q_CLUSTER["timeout"] / 2
    page = MutualAidPage.objects.live().public().first()
    if settings.DEMO_SITE or not is_on(MUTUAL_AID) or page is None:
        return None
    group = list(_to_ask()[:GROUP])
    if not group:
        return None

    sent = 0
    finished = False
    club_email = _club_email()
    # An error ends the job until tomorrow: the next emails would find the same mail server.
    with mail_errors_logged("The question to the helpers"), get_connection() as connection:
        for helper in group:
            if monotonic() > deadline:
                break
            message = _email_for(helper, page, club_email, connection)
            if _claim(helper):
                message.send()
                sent += 1
        finished = True
    if finished and sent and _to_ask().exists():
        async_task(f"{__name__}.ask_helpers")
    logger.info("Helpers asked about people who are not members: %s", sent)
    return {"sent": sent}


def _to_ask():
    """Only who wants emails from the site, at an address that certainly is theirs."""
    verified = EmailAddress.objects.filter(
        user=OuterRef("pk"), email__iexact=OuterRef("email"), verified=True
    )
    return (
        helpers_today()
        .filter(Exists(verified), aid_question_due=True, aid_open_since=None)
        .filter(aid_requests=True, email_notifications=True)
        .order_by("pk")
    )


def _claim(helper):
    """
    Before the email leaves, and in the database: if the worker stops now, or another one
    does the same job, nobody gets two. It is better to lose an email than to repeat it.

    The conditions are on the updated row, not in a list of keys: PostgreSQL checks them
    again when it has waited for another worker.
    """
    return (
        _to_ask()
        .filter(pk=helper.pk)
        .update(aid_question_due=False, aid_question_sent_on=timezone.localdate())
    )


def _club_email():
    site = Site.objects.filter(is_default_site=True).first()
    return SiteSettings.for_site(site).email if site else ""


def _email_for(helper, page, club_email, connection):
    with override(get_email_language(helper)):
        page = page.localized
        body = render_to_string(
            "mutual_aid/emails/open_requests_question.txt",
            {
                "site_name": club_name(),
                "link": page.full_url + page.reverse_subpage("open_requests"),
            },
        )
        subject = _("Can people who are not members ask you for help?")
    return EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[helper.email],
        reply_to=[club_email] if club_email else None,
        headers={"Auto-Submitted": "auto-generated"},
        connection=connection,
    )
