"""
Wagtail admin registration for notification models.

Uses Wagtail's ModelViewSet to provide list/inspect views inside
the Wagtail admin sidebar.
"""

from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import register_permission_policy

from apps.core.admin_words import InspectView, YesNoColumn

from .models import NotificationQueue, PushSubscription


class NotificationQueueViewSet(ModelViewSet):
    """Admin viewset for NotificationQueue entries."""

    model = NotificationQueue
    icon = "mail"
    add_to_admin_menu = False  # added via group in wagtail_hooks
    exclude_form_fields = []
    list_display = [
        "title",
        "notification_type",
        "recipient",
        "channel",
        "status",
        "created_at",
        "sent_at",
    ]
    list_filter = ["status", "channel", "notification_type"]
    search_fields = ["title", "body"]
    ordering = ["-created_at"]
    inspect_view_enabled = True
    inspect_view_class = InspectView
    copy_view_enabled = False


class PushSubscriptionPermissionPolicy(ModelPermissionPolicy):
    """The browser of the member registers a device. Staff can look at it and delete it."""

    def user_has_permission(self, user, action):
        return action in ("view", "delete") and super().user_has_permission(user, action)


register_permission_policy(
    PushSubscription, PushSubscriptionPermissionPolicy(PushSubscription), exact_class=True
)


class PushSubscriptionViewSet(ModelViewSet):
    """Admin viewset for PushSubscription entries."""

    model = PushSubscription
    icon = "notification"
    add_to_admin_menu = False
    exclude_form_fields = []
    list_display = [
        "user",
        YesNoColumn(PushSubscription, "is_active"),
        "created_at",
        "last_used",
        "user_agent",
    ]
    list_filter = ["is_active"]
    search_fields = ["user__username", "user__email"]
    ordering = ["-created_at"]
    inspect_view_enabled = True
    inspect_view_class = InspectView
    # With the address and the keys anybody could send notices to the device.
    inspect_view_fields_exclude = ["endpoint", "p256dh_key", "auth_key"]
    copy_view_enabled = False
