"""
Notification system models.

Provides a notification queue for email, push, and in-app delivery,
push subscription management, token-based unsubscribe, and a
NotificationsPage (RoutablePageMixin) for history and mark-read.
"""

import json

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from wagtail.admin.panels import FieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField
from wagtail.models import Page

from apps.core.sections import OnePerLanguageMixin


# ---------------------------------------------------------------------------
# Notification type choices
# ---------------------------------------------------------------------------

# A decision that waits for the staff. It is work, not news: it leaves at once, whatever
# the person chose for the notifications, and has no unsubscribe link.
STAFF_TASK = "staff_task"

# A member is stuck on the road and asks this person. It leaves at once too, but who does not
# want these messages gets none.
MEMBER_ASKS_FOR_HELP = "mutual_aid_request"

# News about a registration of the person, who expects it now, not tomorrow. Most say until when
# to pay, and a weekly digest could arrive later than that. Who has lost the place can still
# register again.
OWN_REGISTRATION = (
    "event_registered",
    "payment_confirmed",
    "payment_instructions",
    "payment_expired",
    "waitlist_promoted",
)

# Never in a digest, and not counted by the limits that hold back the news.
IMMEDIATE = (STAFF_TASK, MEMBER_ASKS_FOR_HELP, *OWN_REGISTRATION)

# Above five emails a day the others are dropped. The answer about a photo can wait for
# the digest that the person chose, but it must arrive.
NO_DAILY_LIMIT = (*IMMEDIATE, "photo_approved")

NOTIFICATION_TYPE_CHOICES = [
    # Content notifications
    ("news_published", _("News published")),
    ("event_published", _("Event published")),
    ("event_reminder", _("Event reminder")),
    ("weekend_favorites", _("Weekend favorites")),
    ("registration_opens", _("Registration opens")),
    ("photo_approved", _("Decisions about your photos")),
    ("photo_position", _("Place of your photos")),
    ("membership_expiring", _("Membership expiring")),
    # Partner / federation
    ("partner_news", _("Partner news")),
    ("partner_events", _("Partner events")),
    ("partner_event_interest", _("Partner event interest")),
    ("partner_event_comment", _("Partner event comment")),
    ("partner_event_cancelled", _("Partner event cancelled")),
    # Mutual-aid
    ("aid_request", _("Aid request")),
    (MEMBER_ASKS_FOR_HELP, _("Mutual aid request")),
    # Event registration
    ("event_registered", _("Event registration confirmed")),
    ("payment_instructions", _("Payment instructions")),
    ("payment_confirmed", _("Payment confirmed")),
    ("payment_expired", _("Payment expired")),
    ("registration_cancelled", _("Registration cancelled")),
    ("waitlist_promoted", _("Promoted from waitlist")),
    (STAFF_TASK, _("Task for staff")),
]

CHANNEL_CHOICES = [
    ("email", _("Email")),
    ("push", _("Push notification")),
    ("in_app", _("In-app notification")),
]

STATUS_CHOICES = [
    ("pending", _("Pending")),
    ("sending", _("Sending")),
    ("sent", _("Sent")),
    ("failed", _("Failed")),
    ("skipped", _("Skipped")),
]


# ---------------------------------------------------------------------------
# Mapping: notification_type -> user preference field
# ---------------------------------------------------------------------------

NOTIFICATION_PREFERENCE_MAP = {
    "news_published": "news_updates",
    "event_published": "event_updates",
    "event_reminder": "event_reminders",
    "weekend_favorites": "event_updates",
    "registration_opens": "event_updates",
    "membership_expiring": "membership_alerts",
    "partner_news": "partner_updates",
    "partner_events": "partner_events",
    "partner_event_interest": "partner_events",
    "partner_event_comment": "partner_event_comments",
    "partner_event_cancelled": "partner_events",
    "aid_request": "aid_requests",
    MEMBER_ASKS_FOR_HELP: "aid_requests",
    "event_registered": "event_updates",
    "payment_instructions": "event_updates",
    "payment_confirmed": "event_updates",
    "payment_expired": "event_updates",
    "registration_cancelled": "event_updates",
    "waitlist_promoted": "event_updates",
}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class NotificationQueue(models.Model):
    """
    Single notification entry destined for one recipient via one channel.
    """

    notification_type = models.CharField(
        _("notification type"),
        max_length=50,
        choices=NOTIFICATION_TYPE_CHOICES,
        db_index=True,
    )

    # Generic relation to the triggering content object (optional)
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("content type"),
    )
    # Text, because partner events and aid requests have a UUID
    object_id = models.CharField(
        _("object ID"),
        max_length=36,
        null=True,
        blank=True,
    )
    content_object = GenericForeignKey("content_type", "object_id")

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name=_("recipient"),
    )

    channel = models.CharField(
        _("channel"),
        max_length=10,
        choices=CHANNEL_CHOICES,
    )

    status = models.CharField(
        _("status"),
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
    )

    title = models.CharField(_("title"), max_length=255)
    body = models.TextField(_("body"))
    url = models.CharField(_("URL"), max_length=500, blank=True, default="")

    scheduled_for = models.DateTimeField(
        _("scheduled for"),
        null=True,
        blank=True,
        db_index=True,
    )
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    # When a run of the queue took the row, and how many runs did
    claimed_at = models.DateTimeField(null=True, blank=True, editable=False)
    attempts = models.PositiveSmallIntegerField(default=0, editable=False)

    error_message = models.TextField(_("error message"), blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "scheduled_for"]),
            models.Index(fields=["recipient", "created_at"]),
            models.Index(fields=["notification_type", "status"]),
        ]
        verbose_name = _("notification")
        verbose_name_plural = _("notifications")

    def __str__(self):
        return f"[{self.get_status_display()}] {self.title} -> {self.recipient}"

    @property
    def channel_names(self):
        """Each channel of a notice of ``history_of`` with its name."""
        names = dict(CHANNEL_CHOICES)
        return [(channel, names.get(channel, channel)) for channel in self.channels]


class PushSubscription(models.Model):
    """
    Web Push subscription registered by a user's browser.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
        verbose_name=_("user"),
    )
    endpoint = models.TextField(_("endpoint"))
    p256dh_key = models.TextField(_("p256dh key"))
    auth_key = models.TextField(_("auth key"))
    is_active = models.BooleanField(_("active"), default=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    last_used = models.DateTimeField(_("last used"), null=True, blank=True)
    user_agent = models.TextField(_("user agent"), blank=True, default="")

    class Meta:
        unique_together = [("user", "endpoint")]
        verbose_name = _("push subscription")
        verbose_name_plural = _("push subscriptions")

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}: {self.user}"


class UnsubscribeToken(models.Model):
    """
    HMAC-based token allowing one-click unsubscribe without login.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="unsubscribe_tokens",
        verbose_name=_("user"),
    )
    notification_type = models.CharField(
        _("notification type"),
        max_length=50,
        choices=NOTIFICATION_TYPE_CHOICES,
    )
    token = models.CharField(
        _("token"),
        max_length=64,
        unique=True,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    # Only for the types that are not in NOTIFICATION_PREFERENCE_MAP
    unsubscribed_at = models.DateTimeField(
        _("Unsubscribed at"), null=True, blank=True
    )

    class Meta:
        unique_together = [("user", "notification_type")]
        verbose_name = _("unsubscribe token")
        verbose_name_plural = _("unsubscribe tokens")

    def __str__(self):
        return f"Unsub {self.notification_type} for {self.user}"


# ---------------------------------------------------------------------------
# Wagtail page – Notification history + mark-read
# ---------------------------------------------------------------------------


class NotificationsPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Lists the authenticated user's sent notifications with pagination,
    and provides a mark-read AJAX sub-route.
    """

    intro = RichTextField(blank=True, verbose_name=_("Intro text"))

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    parent_page_types = ["website.HomePage"]
    subpage_types = []
    template = "notifications/history.html"

    class Meta:
        verbose_name = _("Notifications page")
        verbose_name_plural = _("Notifications pages")

    # -- main view (history list) ------------------------------------------

    def serve(self, request, *args, **kwargs):
        from django.contrib.auth.decorators import login_required

        @login_required
        def _inner(request):
            return super(NotificationsPage, self).serve(request, *args, **kwargs)
        return _inner(request)

    def get_context(self, request, *args, **kwargs):
        from django.core.paginator import Paginator

        from apps.notifications.services import history_of

        ctx = super().get_context(request, *args, **kwargs)

        paginator = Paginator(history_of(request.user), 25)
        page_number = request.GET.get("page", 1)
        page_obj = paginator.get_page(page_number)

        ctx["notifications"] = page_obj
        ctx["paginator"] = paginator
        ctx["page_obj"] = page_obj
        ctx["is_paginated"] = page_obj.has_other_pages()
        return ctx

    # -- mark-read sub-route -----------------------------------------------

    @route(r"^mark-read/(?P<pk>\d+)/$", name="mark_read")
    def mark_read(self, request, pk):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "login required"}, status=403)
        if request.method != "POST":
            return JsonResponse({"error": "POST required"}, status=405)

        notification = get_object_or_404(
            NotificationQueue,
            pk=pk,
            recipient=request.user,
        )

        if not notification.sent_at:
            notification.sent_at = timezone.now()
            notification.save(update_fields=["sent_at"])

        return JsonResponse({"ok": True, "pk": notification.pk})
