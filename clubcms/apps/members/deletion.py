"""
A member asks from the site for the deletion of their account, and staff confirm it.

The account goes as after the months of a former member, see retention.py, and with it what
the site finds by the confirmed email addresses: here the person wants nothing to stay.

Whoever can delete a member in the admin can confirm. Until then the member can take the
request back, and nothing changes.

The pages of the admin that delete accounts without a request use ``delete``.
"""

import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext_lazy, override
from django.utils.translation import gettext as _

from apps.core.email_links import complete_address
from apps.events.cancellations import after_change, mark_cancelled
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import refunds_to_decide, report_to_staff, write_down_refund
from apps.events.retention import PASSENGER_FIELDS, forget_people
from apps.events.staff import tell_staff
from apps.members.email_addresses import confirmed_addresses, sent_from
from apps.members.models import ClubUser, DeletionRequest
from apps.members.retention import area_url, erase, site_settings
from apps.members.staff_accounts import is_staff_account, why_not
from apps.mutual_aid.models import AidRequest
from apps.notifications.services import get_email_language
from apps.website.models import ContactMessage, PartnerPage
from apps.website.models.newsletter import NewsletterSubscription
from apps.website.services_contact import mail_errors_logged

logger = logging.getLogger(__name__)

PERMISSION = "members.delete_clubuser"
OPEN_HELP = ("open", "accepted", "in_progress")


class NotDeleted(Exception):
    """Nothing was deleted. The text says why, to the staff."""


def is_for_staff(member):
    """Whoever works in the admin, or owns the site, is not deleted this way."""
    return is_staff_account(member)


def ask(member):
    """Store the request of a member. Nothing new if there is one already."""
    request, is_new = DeletionRequest.objects.get_or_create(user=member)
    tell_about(request)
    if is_new:
        _tell_the_member(member)
    return request


def withdraw(member):
    """Returns False if there was nothing to take back."""
    return bool(DeletionRequest.objects.filter(user=member).delete()[0])


def tell_about(request):
    """
    One notice for each request, to whoever can confirm it. Without the name: an email
    stays in many places.
    """
    try:
        tell_staff(
            request,
            title=gettext_lazy("A member asks for the deletion of their account"),
            body=gettext_lazy(
                "Open the page to see who it is and what happens to their registrations. "
                "Nothing is deleted until you confirm."
            ),
            url=reverse("members_deletion", args=[request.user_id]),
            permission=PERMISSION,
        )
    except Exception as error:
        # The request is stored, and the job of every hour tries again.
        logger.error(
            "The staff were not told about the deletion request %s: %s",
            request.pk,
            type(error).__name__,
        )


def _tell_the_member(member):
    """
    At once, and whatever the member chose for the notifications: it is about the account.
    Who reads it may not be who asked, so it says how to stop the deletion.
    """
    # The request is stored: an email that cannot be written must not show an error page.
    with mail_errors_logged("The email about a request for deletion"):
        message = _email_to(
            member,
            gettext_lazy("Your request to delete your account on %(site)s"),
            "members/emails/deletion_asked.txt",
            page_language=get_language(),
        )
        if message:
            message.send()


def tell_about_waiting():
    """Runs every hour, see apps/core/schedules.py: for what nobody could be told before."""
    for request in DeletionRequest.objects.all():
        tell_about(request)


def _of(member, link, email):
    """The rows of the account, and those without an account but with one of its addresses."""
    without_account = sent_from(email, confirmed_addresses(member)) & Q(**{link: None})
    return Q(**{link: member}) | without_account


def coming_registrations(member):
    """The registrations of the member to the events that are not over."""
    return (
        EventRegistration.objects.ending_since(timezone.now())
        .filter(_of(member, "user", "email"))
        .exclude(status="cancelled")
        .select_related("event")
        .order_by("event__start_date", "pk")
    )


def paid(registrations):
    """
    Those that stop the deletion. Afterwards nobody knows any more whose money it was, so
    first staff decide about the refund and cancel the registration.
    """
    return registrations.filter(payment_status="paid", payment_amount__gt=0)


def why_not_yet():
    return _("The member has paid for an event that is not over. First decide about the refund and cancel that registration.")


def late_payments(member):
    """Money that arrived when no registration waited for it, until staff decide about it."""
    registrations = EventRegistration.objects.filter(_of(member, "user", "email"))
    return LatePayment.objects.waiting().filter(registration__in=registrations)


def as_passenger(member):
    """The registrations of other people where the member is the passenger."""
    return EventRegistration.objects.filter(_of(member, "passenger_member", "passenger_email"))


def help_requests(member):
    """The requests for help that the member sent, and those that wait for the member."""
    sent = AidRequest.objects.filter(_of(member, "requester_user", "requester_email"))
    return sent, AidRequest.objects.filter(helper=member)


def consequences(member):
    """What the staff must know before they delete this account: see consequences.html."""
    coming = coming_registrations(member)
    help_sent, help_received = help_requests(member)
    is_open = {"status__in": OPEN_HELP}
    return {
        "person": member,
        "coming": coming,
        "to_refund": paid(coming),
        "late_payments": late_payments(member).exists(),
        "passenger_in": as_passenger(member)
        .ending_since(timezone.now())
        .exclude(status="cancelled")
        .count(),
        "help_sent": help_sent.filter(**is_open).exists(),
        "help_received": help_received.filter(**is_open).exists(),
        "pending_requests": member.membership_requests.filter(status="pending").exists(),
        "partner_pages": PartnerPage.objects.filter(partner_owner=member),
    }


def _left_open(member):
    """The same for after the deletion: what somebody still has to do, without the person."""
    now = consequences(member)
    texts = [
        _("A bank transfer with the reference %(reference)s was expected for %(title)s.")
        % {"reference": registration.payment_reference or "-", "title": registration.event.title}
        for registration in now["coming"]
        if registration.awaits_transfer
    ]
    if now["late_payments"] or any(map(refunds_to_decide, now["coming"])):
        texts.append(_("A payment still waits for your decision, in Payments to check."))
    if now["help_sent"]:
        texts.append(_("An open request for help of this person was deleted."))
    if now["help_received"]:
        texts.append(
            _("Somebody was waiting for the help of this person, and that request was deleted.")
        )
    return texts


def confirm(pk, by):
    """
    Delete the account that asked for it. Raises NotDeleted, and then nothing has changed.

    Returns whether the person got the last email.
    """
    with transaction.atomic():
        # Locked, the account first as in the job of the night: the member can take the
        # request back in the same moment, and the job can delete the account.
        member = ClubUser.objects.select_for_update().filter(pk=pk).first()
        request = DeletionRequest.objects.select_for_update().filter(user=member).first()
        if member is None or request is None:
            raise NotDeleted(
                _("There is nothing to delete: the member took the request back, or a colleague has already confirmed it.")
            )
        if reason := why_not(by, member):
            raise NotDeleted(reason)
        if is_for_staff(member):
            raise NotDeleted(
                _("This account can open the admin. First take its role away, then confirm.")
            )
        goodbye = _goodbye(member)
        cancelled, refunds = _delete(member, by)
    logger.info("Account %s deleted at the request of the member, confirmed by %s", pk, by.pk)
    _give_the_places(cancelled, refunds)
    return _send(goodbye)


def delete(pk, by):
    """
    Delete an account that staff chose in the admin, also one of the staff. Raises NotDeleted,
    and then nothing has changed.

    Nobody writes to the person, unless they had asked for it. Returns what is left open, as
    sentences for the staff.
    """
    with transaction.atomic():
        member = ClubUser.objects.select_for_update().filter(pk=pk).first()
        if member is None:
            return []
        if reason := why_not(by, member):
            raise NotDeleted(reason)
        left_open = _left_open(member)
        has_asked = DeletionRequest.objects.filter(user=member).exists()
        goodbye = _goodbye(member) if has_asked else None
        cancelled, refunds = _delete(member, by)
    logger.info("Account %s deleted in the admin by %s", pk, by.pk)
    _give_the_places(cancelled, refunds)
    _send(goodbye)
    return left_open


def _delete(member, by):
    """
    Returns the cancelled registrations and the money that staff have to decide about, for
    ``_give_the_places`` after the commit.
    """
    coming = coming_registrations(member)
    if paid(coming).exists():
        raise NotDeleted(why_not_yet())
    cancelled = [mark_cancelled(registration.pk) for registration in coming]
    cancelled = list(filter(None, cancelled))
    # The club can have money also if the payment is set to pending.
    refunds = [late for _before, after in cancelled for late in write_down_refund(after)]
    _forget_the_address(member)
    erase(member, by)
    return cancelled, refunds


def _give_the_places(cancelled, refunds):
    """
    To the waiting lists, whose people get an email: only after the deletion, which until then
    could still fail. The member knows, and gets no message about it. Staff hear about the
    money that they have to decide about.
    """
    for before, after in cancelled:
        try:
            after_change(before, after, tell=False)
        except Exception as error:
            logger.error(
                "The places of a cancelled registration to the event %s stay free: %s",
                before.event_id,
                type(error).__name__,
            )
    for late in refunds:
        report_to_staff(late)


def _forget_the_address(member):
    """What has no link to the account. Before the deletion, which takes the addresses away."""
    forget_people(EventRegistration.objects.filter(_of(member, "user", "email"), user=None))
    # The registration is of somebody else, who still comes.
    as_passenger(member).update(**dict.fromkeys(PASSENGER_FIELDS, ""))
    sent, _received = help_requests(member)
    sent.delete()
    own = sent_from("email", confirmed_addresses(member))
    NewsletterSubscription.objects.filter(own).delete()
    ContactMessage.objects.filter(own).delete()


def _goodbye(member):
    """The last email, written while the account is there. None without an address."""
    return _email_to(
        member,
        gettext_lazy("Your account on %(site)s was deleted"),
        "members/emails/deletion_done.txt",
    )


def _email_to(member, subject, template, page_language=""):
    """An email about the account itself, in the language of the member."""
    if not member.email:
        return None
    club = site_settings()
    with override(get_email_language(member, page_language)):
        context = {
            "username": member.username,
            "name": member.get_visible_name(),
            "site_name": club.resolved_site_name,
            "club_email": club.email,
            "day": timezone.localdate(),
            "profile_url": area_url("profile") + "#data",
            "password_url": complete_address(reverse("account_change_password")),
        }
        return EmailMessage(
            subject=str(subject) % {"site": club.resolved_site_name},
            body=render_to_string(template, context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[member.email],
            reply_to=[club.email] if club.email else None,
            headers={"Auto-Submitted": "auto-generated"},
        )


def _send(message):
    """After the deletion, so an email never says what did not happen."""
    is_sent = False
    if message:
        with mail_errors_logged("The email about a deletion that the member asked for"):
            is_sent = bool(message.send())
    return is_sent
