"""
Signals for the events app.

Sends notifications when event registrations are created.
Uses the notification queue for authenticated users and direct
email for guest registrations.
"""

import logging
from html import unescape

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete
from django.dispatch import receiver
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import strip_tags
from django.utils.text import format_lazy
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _

from apps.core.mail import with_email_note
from apps.events.models import EventRegistration

logger = logging.getLogger(__name__)


@receiver(post_save, sender=EventRegistration)
def on_registration_created(sender, instance, created, **kwargs):
    """Tell the person about a new registration: confirmed, to pay or on the waiting list."""
    from apps.events.closing import remember_told
    from apps.events.payment import deadline_note
    from apps.notifications.services import (
        create_notification,
        notifications_are_paused,
    )

    if not created or notifications_are_paused() or instance.status == "cancelled":
        return

    user = instance.user
    if not user:
        # The event is locked until the commit: the mail server must not make others wait.
        transaction.on_commit(lambda: send_registration_email(instance))
        return

    if instance.status == "waitlist":
        body = with_email_note(_(
            "There are not enough places left for {event} on {date}: you are on the "
            "waiting list. We will write to you if a place becomes free."
        ))
    else:
        body = _("You are registered for {event} on {date}.")
        if instance.awaits_payment:
            body = format_lazy(
                "{} {}",
                body,
                _("Your place is booked. The club confirms it when the payment arrives."),
            )

    notices = create_notification(
        notification_type="event_registered",
        title=lambda: _title(instance),
        body=lambda: "{} {}".format(
            body.format(
                event=instance.event.title,
                date=date_format(localtime(instance.event.original.start_date), "DATETIME_FORMAT"),
            ),
            deadline_note(instance),
        ).strip(),
        url=instance.event.url,
        recipients=[user],
        channels=["email"],
        content_object=instance,
        scheduled_for=None,
    )
    if instance.awaits_payment:
        remember_told(instance, notices)


@receiver(pre_delete, sender=EventRegistration)
def before_registration_is_deleted(sender, instance, **kwargs):
    """
    The payments lose their registration: remember what staff have to decide about. Without the
    registration nobody could find the name in the book of the money, for example to delete the
    data of the person, so the name goes now.
    """
    from apps.events import ledger
    from apps.events.payment import refunds_to_decide

    instance.refunds_before_deletion = refunds_to_decide(instance)
    ledger.keep_what_is_left(instance)
    ledger.forget([instance.pk])


@receiver(post_delete, sender=EventRegistration)
def on_registration_deleted(sender, instance, **kwargs):
    """
    The places go to the waiting list, for example those of a deleted account.

    If it was paid, staff decide about the money. Staff who delete a registration cancel
    it first, and the person hears about it.
    """
    from apps.notifications.services import notifications_are_paused

    if instance.holds_seats and not notifications_are_paused():
        transaction.on_commit(lambda: _after_deletion(instance))


def _after_deletion(registration):
    from apps.events.payment import report_to_staff, write_down_refund
    from apps.events.utils import promote_from_waitlist
    from apps.website.models.pages import EventDetailPage

    # Without the event, it was the event that was deleted.
    event = EventDetailPage.objects.filter(pk=registration.event_id).first()
    if event and event.original.start_date > timezone.now():
        promote_from_waitlist(event)
        for refund in write_down_refund(registration, deleted=True):
            report_to_staff(refund)


def _title(registration):
    if registration.status == "waitlist":
        title = _("Waiting list: {event}")
    elif registration.status == "cancelled":
        if registration.payment_status == "expired":
            title = _("Payment expired: {event}")
        else:
            title = _("Registration cancelled: {event}")
    elif registration.awaits_payment:
        title = _("Registration received: {event}")
    else:
        title = _("Registration confirmed: {event}")
    return title.format(event=registration.event.title)


def send_registration_email(registration, paid_amount=None, news=None):
    """
    Tell a guest, who has no account, what the status of the registration means.

    With ``paid_amount`` the news is the payment that has just arrived. ``news``, a title
    and a sentence, tells about one that did not arrive or that the club gave back, or that
    the person has cancelled.

    A member gets only this last one, because it answers what the account has just done: the
    rest goes with the notifications, which the member can switch off. The caller activates
    the language.

    Returns whether the email has left.
    """
    from apps.core.email_links import complete_address
    from apps.core.languages import address_in
    from apps.events.cancellations import can_cancel
    from apps.events.closing import remember_told
    from apps.events.guests import guest_url
    from apps.events.payment import (
        NOT_A_TAX_DOCUMENT,
        closed_note,
        deadline_note,
        payment_details,
    )
    from apps.events.utils import events_area_url, site_of

    member = registration.user
    address = member.email if member else registration.email
    if not address:
        return False

    try:
        # The text about a bank transfer has its own.
        has_note = not (registration.awaits_transfer or paid_amount)
        note = deadline_note(registration) if has_note else ""
        html = render_to_string(
            "events/emails/registration_confirmation.html",
            {
                "registration": registration,
                "event": registration.event,
                "registration_url": "" if member else guest_url(registration, full=True),
                "registrations_url": complete_address(
                    events_area_url(
                        "my_registrations", default="", site=site_of(registration.event)
                    )
                )
                if member
                else "",
                "can_cancel": can_cancel(registration),
                "event_url": address_in(registration.guest_language, registration.event),
                "paid_amount": paid_amount,
                "payment_details": payment_details(registration) if paid_amount else [],
                "not_a_tax_document": NOT_A_TAX_DOCUMENT,
                "news": news,
                "closed_note": closed_note(registration),
                "deadline_note": note,
            },
        )
        text_body = unescape(strip_tags(html))
        subject = _title(registration)
        if paid_amount:
            subject = _("Payment received: {event}").format(event=registration.event.title)
        elif news:
            subject = news[0]

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[address],
        )
        msg.attach_alternative(html, "text/html")
        msg.send()
    except Exception:
        logger.exception(
            "Failed to send the email about registration %s",
            registration.pk,
        )
        return False
    if note:
        remember_told(registration)
    return True
