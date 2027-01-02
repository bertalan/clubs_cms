"""
Django-Q2 background tasks for the notification system.

Each function is a standalone importable callable suitable for
``django_q.tasks.async_task``. When they run is written in apps/core/schedules.py.
"""

import logging
from datetime import timedelta
from time import monotonic

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_noop, override
from django_q.tasks import async_task

from apps.website.models.settings import club_name

from .models import IMMEDIATE, NotificationQueue, PushSubscription
from .services import (
    build_digest_html,
    create_notification,
    get_email_language,
    page_address,
    send_email_notification,
    send_push_notification,
    skip_old_notifications,
)

logger = logging.getLogger(__name__)

User = get_user_model()

# The privacy page says both, see apps/website/collected_data.py.
KEEP_DAYS = 90
DEVICE_DAYS = 90


# ---------------------------------------------------------------------------
# Queue processing (runs every 5 minutes)
# ---------------------------------------------------------------------------


# A row that was being sent when its run was killed is sent again, but only once:
# the email could be what stops the worker, or it could have left already.
MAX_ATTEMPTS = 2


def _claim(notification):
    """Take a waiting row before sending it. False if another run has it."""
    return NotificationQueue.objects.filter(
        pk=notification.pk, status="pending"
    ).update(status="sending", claimed_at=timezone.now(), attempts=F("attempts") + 1)


def send_now(notification):
    """Send an email of the queue at once, for a job that has to know if it has left."""
    return bool(_claim(notification)) and send_email_notification(notification)


def _release_abandoned():
    """Free the rows of runs that were killed: no run lasts longer than the timeout."""
    cutoff = timezone.now() - timedelta(seconds=2 * settings.Q_CLUSTER["timeout"])
    abandoned = NotificationQueue.objects.filter(
        status="sending", claimed_at__lt=cutoff
    )
    given_up = abandoned.filter(attempts__gte=MAX_ATTEMPTS).update(
        status="failed", error_message="The worker stopped twice while sending"
    )
    again = abandoned.update(status="pending")
    if given_up or again:
        logger.warning(
            "Notifications left by a run that was killed: %d wait again, %d given up",
            again,
            given_up,
        )


def process_notification_queue():
    """
    Process pending immediate notifications.

    Picks up ``NotificationQueue`` entries with ``status='pending'`` that
    either have no ``scheduled_for`` or whose ``scheduled_for`` is in the
    past.  Dispatches each to the appropriate channel handler. Two runs can
    overlap: each row is taken with ``_claim`` just before it is sent.

    Runs every 5 minutes, see apps/core/schedules.py.
    """
    _release_abandoned()
    skip_old_notifications()

    now = timezone.now()
    pending = NotificationQueue.objects.filter(
        status="pending",
    ).filter(
        Q(scheduled_for__isnull=True) | Q(scheduled_for__lte=now),
    ).exclude(
        # The digest jobs send these
        ~Q(notification_type__in=IMMEDIATE),
        channel="email",
        recipient__digest_frequency__in=["daily", "weekly"],
    ).select_related("recipient").order_by("created_at")[:200]

    # The worker kills a job that is too slow. The rest goes with the next run.
    deadline = monotonic() + settings.Q_CLUSTER["timeout"] / 2

    sent_count = 0
    fail_count = 0

    for notification in pending:
        if monotonic() > deadline:
            break
        if not _claim(notification):
            continue
        try:
            if notification.channel == "email":
                ok = send_email_notification(notification)
            elif notification.channel == "push":
                ok = send_push_notification(notification)
            elif notification.channel == "in_app":
                # In-app notifications are marked sent immediately
                notification.status = "sent"
                notification.sent_at = now
                notification.save(update_fields=["status", "sent_at"])
                ok = True
            else:
                notification.status = "skipped"
                notification.error_message = f"Unknown channel: {notification.channel}"
                notification.save(update_fields=["status", "error_message"])
                ok = False

            if ok:
                sent_count += 1
            else:
                fail_count += 1

        except Exception as exc:
            logger.exception(
                "Error processing notification %s: %s", notification.pk, exc
            )
            notification.status = "failed"
            notification.error_message = str(exc)[:1000]
            notification.save(update_fields=["status", "error_message"])
            fail_count += 1

    logger.info(
        "Notification queue processed: %d sent, %d failed/skipped",
        sent_count,
        fail_count,
    )
    return {"sent": sent_count, "failed": fail_count}


# ---------------------------------------------------------------------------
# Digests (daily at 07:00, weekly on Monday at 07:00)
# ---------------------------------------------------------------------------


def send_daily_digest(user_ids=None):
    """Send the waiting notifications in one email, if ``digest_frequency='daily'``."""
    return _send_digests("daily", gettext_noop("Daily digest - {date}"), 50, user_ids)


def send_weekly_digest(user_ids=None):
    """The same for ``digest_frequency='weekly'``."""
    return _send_digests(
        "weekly", gettext_noop("Weekly digest - {date}"), 100, user_ids
    )


def _for_digests():
    return NotificationQueue.objects.filter(channel="email", status="pending").exclude(
        notification_type__in=IMMEDIATE
    )


def _send_digests(frequency, subject, limit, user_ids):
    """
    Send one digest of at most ``limit`` notifications to each member.

    The worker kills a job that is too slow, so a run stops before and a new task
    goes on with ``user_ids``, the members who are left.
    """
    skip_old_notifications()
    if user_ids is None:
        user_ids = (
            User.objects.filter(
                is_active=True,
                digest_frequency=frequency,
                notifications__in=_for_digests(),
            )
            .exclude(email="")
            .order_by("pk")
            .values_list("pk", flat=True)
            .distinct()
        )
    left = list(user_ids)
    deadline = monotonic() + settings.Q_CLUSTER["timeout"] / 2
    sent_count = 0
    while left and monotonic() < deadline:
        user = User.objects.filter(pk=left[0], is_active=True).first()
        if user and _send_digest(user, subject, limit):
            sent_count += 1
        del left[0]
    if left:
        async_task(f"{__name__}.send_{frequency}_digest", left)

    logger.info("%s digests sent: %d, left: %d", frequency, sent_count, len(left))
    return {"digests_sent": sent_count}


def _send_digest(user, subject, limit):
    """Returns whether the email left."""
    pending = _for_digests().filter(recipient=user)
    if not pending.exists():
        return False
    # If the mail server does not answer this raises before any notification is used
    # up, and the worker tries the job again.
    with get_connection() as connection:
        with transaction.atomic():
            notifications = list(
                pending.select_for_update(skip_locked=True).order_by("-created_at")[
                    :limit
                ]
            )
            taken = NotificationQueue.objects.filter(
                pk__in=[notification.pk for notification in notifications]
            )
            # Before the email leaves: if the worker stops now the digest can be
            # lost, but it is never sent twice.
            taken.update(status="sent", sent_at=timezone.now())
        if not notifications:
            return False
        try:
            _digest_email(user, notifications, subject, connection).send()
        except Exception as exc:
            logger.exception("Failed to send the digest of user %s", user.pk)
            taken.update(status="failed", sent_at=None, error_message=str(exc)[:1000])
            return False
    return True


def _digest_line(notification):
    line, link = f"- {notification.title}: {notification.body}", page_address(notification)
    return f"{line}\n  {link}" if link else line


def _digest_email(user, notifications, subject, connection):
    with override(get_email_language(user)):
        html_body = build_digest_html(user, notifications)
        text_body = "\n".join(map(_digest_line, notifications))
        subject = gettext(subject).format(date=date_format(timezone.localdate()))
    msg = EmailMultiAlternatives(
        subject=f"[{club_name()}] {subject}",
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
        connection=connection,
    )
    msg.attach_alternative(html_body, "text/html")
    return msg


# ---------------------------------------------------------------------------
# Membership expiry check (runs daily)
# ---------------------------------------------------------------------------


def _card_url(member):
    """The page with the card, the expiry and the plans, in the language of the member."""
    from apps.members.models import MembersAreaPage

    area = MembersAreaPage.objects.live().first()
    if not area:
        return ""
    with override(get_email_language(member)):
        area = area.localized
    return area.full_url + area.reverse_subpage("card")


def check_expiring_memberships():
    """
    Queue membership expiry reminders on the day the renewal opens and 7 days before expiry.

    A terminated card has nothing to renew. Who has already asked is not told to ask.
    """
    from apps.members.models import RENEWAL_DAYS, MembershipRequest

    today = timezone.localdate()
    waiting = MembershipRequest.objects.filter(user=OuterRef("pk"), status="pending")

    total_queued = 0
    for days in (RENEWAL_DAYS, 7):
        target_date = today + timedelta(days=days)
        expiring_users = (
            User.objects.filter(is_active=True, membership_expiry=target_date)
            .exclude(card_status="terminated")
            .annotate(has_asked=Exists(waiting))
        )

        for user in expiring_users:
            text = (
                gettext_noop(
                    "Your membership expires on {date}. The club has your request and has "
                    "not answered yet."
                )
                if user.has_asked
                else gettext_noop(
                    "Your membership expires on {date}. Renew it to keep your benefits."
                )
            )
            create_notification(
                notification_type="membership_expiring",
                title=lambda: gettext(
                    "Your membership expires in {days} days"
                ).format(days=days),
                body=lambda: gettext(text).format(date=date_format(target_date)),
                url=_card_url(user),
                recipients=[user],
                channels=["email", "push"],
            )
            total_queued += 1

    logger.info("Membership expiry reminders queued: %d", total_queued)
    return {"reminders_queued": total_queued}


# ---------------------------------------------------------------------------
# Cleanup tasks
# ---------------------------------------------------------------------------


def cleanup_old_notifications():
    """
    Delete notifications older than 90 days.  Runs daily.
    """
    cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted_count, _ = NotificationQueue.objects.filter(
        created_at__lt=cutoff,
    ).delete()

    logger.info("Cleaned up %d old notifications", deleted_count)
    return {"deleted": deleted_count}


def cleanup_inactive_subscriptions():
    """
    Delete the push devices that the push service reported as no longer valid and
    those of members who have not come to the site for 90 days.  Runs daily.

    The days count from the last login, or from the day the member turned the device on
    if that is later. The notices do not count: a club can be quiet for months. The
    member can turn the device on again in the notification settings.
    """
    cutoff = timezone.now() - timedelta(days=DEVICE_DAYS)

    deleted_count, _ = PushSubscription.objects.filter(
        Q(is_active=False)
        | Q(created_at__lt=cutoff) & ~Q(user__last_login__gte=cutoff)
    ).delete()

    logger.info("Cleaned up %d inactive push subscriptions", deleted_count)
    return {"deleted": deleted_count}
