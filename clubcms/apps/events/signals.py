"""
Signals for the events app.

Sends notifications when event registrations are created.
Uses the notification queue for authenticated users and direct
email for guest registrations.
"""

import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.template.loader import render_to_string
from django.utils.formats import date_format
from django.utils.html import strip_tags
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _

from apps.events.models import EventRegistration

logger = logging.getLogger(__name__)


@receiver(post_save, sender=EventRegistration)
def on_registration_created(sender, instance, created, **kwargs):
    """Tell the person about a new registration: confirmed, or on the waiting list."""
    from apps.notifications.services import (
        create_notification,
        notifications_are_paused,
    )

    if not created or notifications_are_paused() or instance.status == "cancelled":
        return

    user = instance.user
    if not user:
        # The event is locked until the commit: the mail server must not make others wait.
        transaction.on_commit(lambda: send_guest_email(instance))
        return

    if instance.status == "waitlist":
        body = _(
            "There are not enough places left for {event} on {date}: you are on the "
            "waiting list. We will write to you if a place becomes free."
        )
    else:
        body = _("You are registered for {event} on {date}.")

    create_notification(
        notification_type="event_registered",
        title=lambda: _title(instance),
        body=lambda: body.format(
            event=instance.event.title,
            date=date_format(localtime(instance.event.original.start_date), "DATETIME_FORMAT"),
        ),
        url=instance.event.url,
        recipients=[user],
        channels=["email"],
        content_object=instance,
        scheduled_for=None,
    )


def _title(registration):
    if registration.status == "waitlist":
        title = _("Waiting list: {event}")
    elif registration.status == "cancelled":
        title = _("Payment expired: {event}")
    else:
        title = _("Registration confirmed: {event}")
    return title.format(event=registration.event.title)


def send_guest_email(registration):
    """
    Tell a guest, who has no account, what the status of the registration means.

    The site cancels a guest only for a bank transfer that did not arrive.
    """
    if not registration.email:
        return

    try:
        html = render_to_string(
            "events/emails/registration_confirmation.html",
            {
                "registration": registration,
                "event": registration.event,
            },
        )
        text_body = strip_tags(html)

        msg = EmailMultiAlternatives(
            subject=_title(registration),
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[registration.email],
        )
        msg.attach_alternative(html, "text/html")
        msg.send(fail_silently=True)
    except Exception:
        logger.exception(
            "Failed to send guest confirmation email for registration %s",
            registration.pk,
        )
