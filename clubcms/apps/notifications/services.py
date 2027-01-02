"""
Notification service layer.

Core functions for creating notifications, sending via email/push,
managing unsubscribe tokens, and checking user preferences.
"""

import hmac
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.postgres.expressions import ArraySubquery
from django.core.mail import EmailMultiAlternatives
from django.db.models import Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override

from apps.core.email_links import complete_address
from apps.website.models.settings import club_name
from apps.website.templatetags.website_tags import localize_internal_url

from .models import (
    IMMEDIATE,
    NO_DAILY_LIMIT,
    NOTIFICATION_PREFERENCE_MAP,
    STAFF_TASK,
    NotificationQueue,
    PushSubscription,
    UnsubscribeToken,
)

logger = logging.getLogger(__name__)

User = get_user_model()


# ---------------------------------------------------------------------------
# User preference checks
# ---------------------------------------------------------------------------


def check_user_preference(user, notification_type, channel):
    """
    Return True if *user* has opted in to *notification_type* via *channel*.

    The check follows two levels:
    1. Master channel switch (``email_notifications`` / ``push_notifications``).
    2. Per-type preference field from ``NOTIFICATION_PREFERENCE_MAP``. For a type
       without a field, whether the person used the unsubscribe link.

    A task for staff does not depend on preferences.
    """
    if notification_type == STAFF_TASK:
        return True

    # Master switch
    if channel == "email" and not getattr(user, "email_notifications", True):
        return False
    if channel == "push" and not getattr(user, "push_notifications", False):
        return False

    # Per-type preference
    pref_field = NOTIFICATION_PREFERENCE_MAP.get(notification_type)
    if pref_field:
        return bool(getattr(user, pref_field, True))
    return not UnsubscribeToken.objects.filter(
        user=user, notification_type=notification_type, unsubscribed_at__isnull=False
    ).exists()


# ---------------------------------------------------------------------------
# Rate limiting helpers
# ---------------------------------------------------------------------------


def _email_count_today(user):
    """Emails sent to *user* in the current day, without those that have no limit."""
    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return NotificationQueue.objects.filter(
        recipient=user,
        channel="email",
        status="sent",
        sent_at__gte=today_start,
    ).exclude(notification_type__in=NO_DAILY_LIMIT).count()


def _push_count_last_hour(user):
    """Number of push notifications sent to *user* in the last 60 minutes."""
    one_hour_ago = timezone.now() - timedelta(hours=1)
    return NotificationQueue.objects.filter(
        recipient=user,
        channel="push",
        status="sent",
        sent_at__gte=one_hour_ago,
    ).count()


# ---------------------------------------------------------------------------
# Notification creation
# ---------------------------------------------------------------------------


_paused = ContextVar("notifications_paused", default=False)


@contextmanager
def pause_notifications():
    """
    Announce nothing that happens in this block, for example while demo content loads.

    Nothing enters the queue, so what is already there keeps going.
    """
    token = _paused.set(True)
    try:
        yield
    finally:
        _paused.reset(token)


def notifications_are_paused():
    return _paused.get()


def _evaluate(text):
    return str(text() if callable(text) else text)


def create_notification(
    notification_type,
    title,
    body,
    url="",
    recipients=None,
    channels=None,
    content_object=None,
    scheduled_for=None,
):
    """
    Create ``NotificationQueue`` entries for each recipient x channel pair.

    Parameters
    ----------
    notification_type : str
        One of the keys in ``NOTIFICATION_TYPE_CHOICES``.
    title, body : str, lazy string or function without arguments
        Lazy strings and functions are evaluated for each recipient, in the
        language of that person: the request or the job has another one.
    url : str, optional
        Click-through destination URL.
    recipients : queryset or list of User, optional
        Defaults to all active users.
    channels : list of str, optional
        Subset of ``["email", "push", "in_app"]``.  Defaults to
        ``["email", "push"]``.
    content_object : Model instance, optional
        Triggering content for generic-foreign-key.
    scheduled_for : datetime, optional
        Delay delivery until this time.

    Returns
    -------
    list[NotificationQueue]
        The created (but not yet sent) entries.
    """
    from django.contrib.contenttypes.models import ContentType

    if notifications_are_paused():
        return []

    if channels is None:
        channels = ["email", "push"]

    if recipients is None:
        recipients = User.objects.filter(is_active=True).select_related(
            "wagtail_userprofile"
        )

    ct = None
    obj_id = None
    if content_object is not None:
        ct = ContentType.objects.get_for_model(content_object)
        obj_id = content_object.pk

    created = []
    for user in recipients:
        # Determine effective scheduling based on digest preference
        effective_scheduled = scheduled_for
        if effective_scheduled is None and notification_type not in IMMEDIATE:
            digest = getattr(user, "digest_frequency", "immediate")
            if digest == "daily":
                # Schedule for next digest window (processed by daily digest task)
                effective_scheduled = _next_digest_time("daily")
            elif digest == "weekly":
                effective_scheduled = _next_digest_time("weekly")
            # "immediate" -> None (send now)

        with override(get_email_language(user)):
            user_title, user_body = _evaluate(title), _evaluate(body)

        for channel in channels:
            if not check_user_preference(user, notification_type, channel):
                continue

            notification = NotificationQueue(
                notification_type=notification_type,
                content_type=ct,
                object_id=obj_id,
                recipient=user,
                channel=channel,
                status="pending",
                title=user_title,
                body=user_body,
                url=url,
                scheduled_for=effective_scheduled,
            )
            created.append(notification)

    # Bulk create for efficiency
    if created:
        NotificationQueue.objects.bulk_create(created)

    return created


def history_of(user):
    """
    What the person got, each notice once and with all its ``channels``.

    The queue has a row for each channel, made in the same moment with the same words. Here is
    the one that left first: the email can wait days for the digest.
    """
    moment = timedelta(seconds=5)
    words = ("notification_type", "title", "body", "url")
    sent = NotificationQueue.objects.filter(recipient=user, status="sent")
    same = sent.filter(
        created_at__gte=OuterRef("created_at") - moment,
        created_at__lte=OuterRef("created_at") + moment,
        **{name: OuterRef(name) for name in words},
    )
    before = same.filter(
        Q(sent_at__lt=OuterRef("sent_at")) | Q(sent_at=OuterRef("sent_at"), pk__lt=OuterRef("pk"))
    )
    return (
        sent.exclude(Exists(before))
        .annotate(
            channels=ArraySubquery(same.order_by("channel").values("channel").distinct())
        )
        .order_by("-sent_at", "-pk")
    )


def skip_old_notifications():
    """
    Close the queued notifications older than NOTIFICATION_MAX_AGE_HOURS.

    Every job that sends calls this first, so a worker that starts after a long stop
    does not send the backlog. The age counts from the date chosen for the delivery,
    if there is one: an entry can wait a week for the weekly digest.
    """
    cutoff = timezone.now() - timedelta(hours=settings.NOTIFICATION_MAX_AGE_HOURS)
    return (
        NotificationQueue.objects.filter(status="pending")
        .filter(
            Q(scheduled_for__lt=cutoff)
            | Q(scheduled_for__isnull=True, created_at__lt=cutoff)
        )
        .update(
            status="skipped",
            error_message=f"Older than {settings.NOTIFICATION_MAX_AGE_HOURS} hours",
        )
    )


def _next_digest_time(frequency):
    """
    Return the datetime for the next digest window.

    Daily digests are compiled at 07:00 local time.
    Weekly digests are compiled on Monday at 07:00.
    """
    now = timezone.now()
    tomorrow = (now + timedelta(days=1)).replace(
        hour=7, minute=0, second=0, microsecond=0
    )
    if frequency == "daily":
        return tomorrow
    # weekly -> next Monday 07:00
    days_until_monday = (7 - now.weekday()) % 7
    if days_until_monday == 0 and now.hour >= 7:
        days_until_monday = 7
    return (now + timedelta(days=days_until_monday)).replace(
        hour=7, minute=0, second=0, microsecond=0
    )


# ---------------------------------------------------------------------------
# Email delivery
# ---------------------------------------------------------------------------


def get_email_language(user, page_language=""):
    """
    Return the language code for the emails sent to *user*.

    First what the person chose in the profile of the site. An email that somebody has just
    asked for on a page gives the language of that page too, for who made no choice.
    """
    chosen = getattr(user, "email_language", "")
    if chosen in dict(settings.LANGUAGES):
        return chosen
    return usual_email_language(user, page_language)


def usual_email_language(user, page_language=""):
    """Without a choice: the language of the Wagtail admin account, or the one of the club."""
    profile = getattr(user, "wagtail_userprofile", None)
    language = profile.preferred_language if profile else ""
    if language in dict(settings.LANGUAGES):
        return language
    return page_language or settings.MEMBER_EMAIL_LANGUAGE


def language_of_address(email, page_language=""):
    """The same for an address of the newsletter: its owner may have an account."""
    owner = get_user_model().objects.filter(email__iexact=email)
    return get_email_language(
        owner.select_related("wagtail_userprofile").first(), page_language
    )


def build_email_html(notification):
    """
    Render the HTML version of an email notification.
    """
    context = {
        "notification": notification,
        "unsubscribe_url": _unsubscribe_url_of(notification),
        "site_name": club_name(),
    }
    return render_to_string("notifications/emails/single.html", context)


def _unsubscribe_url_of(notification):
    if notification.notification_type == STAFF_TASK:
        return ""
    return get_unsubscribe_url(notification.recipient, notification.notification_type)


def build_digest_html(user, notifications):
    """
    Render the HTML for a digest email containing multiple notifications.
    """
    # Resolve NotificationsPage URL (Wagtail page)
    from apps.notifications.models import NotificationsPage

    page = NotificationsPage.objects.live().first()
    history_url = page.localized.url if page else ""

    context = {
        "user": user,
        "notifications": notifications,
        # A digest has one link, for the news
        "unsubscribe_url": get_unsubscribe_url(user, "news_published"),
        "site_name": club_name(),
        "history_url": complete_address(history_url or ""),
    }
    return render_to_string("notifications/emails/digest.html", context)


def page_address(notification):
    """The complete address of its page in the active language, as in the HTML, or ""."""
    return complete_address(localize_internal_url(notification.url) or "")


def send_email_notification(notification):
    """
    Send a single email notification.

    Respects the rate limit of 5 emails per user per day, except for ``NO_DAILY_LIMIT``.
    On success sets ``status='sent'``; on failure sets ``status='failed'``.
    """
    user = notification.recipient

    # Rate limit: max 5 emails/day
    limited = notification.notification_type not in NO_DAILY_LIMIT
    if limited and _email_count_today(user) >= 5:
        notification.status = "skipped"
        notification.error_message = "Rate limit: max 5 emails/day exceeded"
        notification.save(update_fields=["status", "error_message"])
        return False

    if not user.email:
        notification.status = "skipped"
        notification.error_message = "User has no email address"
        notification.save(update_fields=["status", "error_message"])
        return False

    try:
        with override(get_email_language(user)):
            html_body = build_email_html(notification)
            unsubscribe_url = _unsubscribe_url_of(notification)
            link = page_address(notification)
        text_body = "\n\n".join(filter(None, [strip_tags(notification.body), link]))

        msg = EmailMultiAlternatives(
            subject=notification.title,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[user.email],
            headers={
                "List-Unsubscribe": f"<{unsubscribe_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }
            if unsubscribe_url
            else None,
        )
        msg.attach_alternative(html_body, "text/html")
        msg.send(fail_silently=False)

        notification.status = "sent"
        notification.sent_at = timezone.now()
        notification.save(update_fields=["status", "sent_at"])
        return True

    except Exception as exc:
        logger.exception("Failed to send email notification %s", notification.pk)
        notification.status = "failed"
        notification.error_message = str(exc)[:1000]
        notification.save(update_fields=["status", "error_message"])
        return False


# ---------------------------------------------------------------------------
# Push delivery
# ---------------------------------------------------------------------------


def send_push_notification(notification):
    """
    Send a Web Push notification via pywebpush.

    Respects the rate limit of 3 pushes per user per hour, except for what cannot wait.
    """
    # A visitor can register any address, and nothing leaves a demo site.
    if settings.DEMO_SITE:
        notification.status = "skipped"
        notification.error_message = "A demo site sends no push notifications"
        notification.save(update_fields=["status", "error_message"])
        return False

    user = notification.recipient

    # Rate limit: max 3 push/hour
    can_wait = notification.notification_type not in IMMEDIATE
    if can_wait and _push_count_last_hour(user) >= 3:
        notification.status = "skipped"
        notification.error_message = "Rate limit: max 3 push/hour exceeded"
        notification.save(update_fields=["status", "error_message"])
        return False

    subscriptions = PushSubscription.objects.filter(user=user, is_active=True)
    if not subscriptions.exists():
        notification.status = "skipped"
        notification.error_message = "No active push subscriptions"
        notification.save(update_fields=["status", "error_message"])
        return False

    vapid_settings = getattr(settings, "WEBPUSH_SETTINGS", {})
    vapid_private_key = vapid_settings.get("VAPID_PRIVATE_KEY", "")
    vapid_admin_email = vapid_settings.get("VAPID_ADMIN_EMAIL", "")

    if not vapid_private_key:
        notification.status = "failed"
        notification.error_message = "VAPID private key not configured"
        notification.save(update_fields=["status", "error_message"])
        return False

    payload = json.dumps(
        {
            "title": notification.title,
            "body": strip_tags(notification.body),
            "url": notification.url,
            "type": notification.notification_type,
        }
    )

    vapid_claims = {
        "sub": f"mailto:{vapid_admin_email}",
    }

    sent_any = False
    errors = []

    for sub in subscriptions:
        try:
            from pywebpush import webpush, WebPushException  # noqa: F811

            webpush(
                subscription_info={
                    "endpoint": sub.endpoint,
                    "keys": {
                        "p256dh": sub.p256dh_key,
                        "auth": sub.auth_key,
                    },
                },
                data=payload,
                vapid_private_key=vapid_private_key,
                vapid_claims=vapid_claims,
            )
            sub.last_used = timezone.now()
            sub.save(update_fields=["last_used"])
            sent_any = True

        except Exception as exc:
            error_msg = str(exc)
            errors.append(error_msg)
            logger.warning(
                "Push failed for subscription %s: %s", sub.pk, error_msg
            )
            # Deactivate subscription on 410 Gone (unsubscribed)
            if "410" in error_msg or "Gone" in error_msg:
                sub.is_active = False
                sub.save(update_fields=["is_active"])

    if sent_any:
        notification.status = "sent"
        notification.sent_at = timezone.now()
        notification.save(update_fields=["status", "sent_at"])
        return True
    else:
        notification.status = "failed"
        notification.error_message = "; ".join(errors)[:1000]
        notification.save(update_fields=["status", "error_message"])
        return False


# ---------------------------------------------------------------------------
# Unsubscribe tokens (HMAC-SHA256)
# ---------------------------------------------------------------------------


def generate_unsubscribe_token(user, notification_type):
    """
    Generate or retrieve a deterministic HMAC-SHA256 token for one-click
    unsubscribe.  Tokens are persisted in ``UnsubscribeToken`` for
    reverse lookup.

    Returns
    -------
    str
        64-character hex token.
    """
    token = _unsubscribe_token(settings.SECRET_KEY, user.pk, notification_type)

    UnsubscribeToken.objects.update_or_create(
        user=user,
        notification_type=notification_type,
        defaults={"token": token},
    )
    return token


def _unsubscribe_token(key, user_pk, notification_type):
    message = f"{user_pk}:{notification_type}"
    return hmac.digest(key.encode("utf-8"), message.encode("utf-8"), "sha256").hex()


def get_unsubscribe_url(user, notification_type):
    """
    Full address of the unsubscribe page, in the active language.

    With the language and the translated path, because an address without them is
    a redirect, or does not exist for a browser in Italian.
    """
    path = reverse(
        "notifications:unsubscribe",
        args=[generate_unsubscribe_token(user, notification_type)],
    )
    return getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/") + path


def verify_unsubscribe_token(token):
    """
    Look up *token* and return ``(user, notification_type)`` or ``None``.
    """
    rows = UnsubscribeToken.objects.select_related("user")
    unsub = rows.filter(token=token).first()
    if unsub is None and (pk := _made_with_an_earlier_key(token)):
        unsub = rows.filter(pk=pk).first()
    return (unsub.user, unsub.notification_type) if unsub else None


def _made_with_an_earlier_key(token):
    """
    The row of a link sent before SECRET_KEY changed, or None.

    The table has only the last token of each person and type, so the earlier ones are made
    again, for all the rows. That happens only while SECRET_KEY_FALLBACKS has a key.
    """
    keys = settings.SECRET_KEY_FALLBACKS
    if not keys or not re.fullmatch(r"[0-9a-f]{64}", token):
        return None
    found = None
    rows = UnsubscribeToken.objects.values_list("pk", "user_id", "notification_type")
    for pk, user_pk, notification_type in rows.iterator():
        for key in keys:
            earlier = _unsubscribe_token(key, user_pk, notification_type)
            if hmac.compare_digest(token, earlier):
                found = pk  # and go on, so the time does not say where it was
    return found


def mask_email(email):
    """
    Mask an email address for display.

    ``john@example.com`` -> ``j***@example.com``
    """
    if not email or "@" not in email:
        return "***@***"
    local, domain = email.rsplit("@", 1)
    if len(local) <= 1:
        masked_local = local[0] + "***"
    else:
        masked_local = local[0] + "***"
    return f"{masked_local}@{domain}"
