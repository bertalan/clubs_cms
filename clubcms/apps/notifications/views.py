"""
Notification views.

Handles unsubscribe flow (token-based, no login) and push subscription
management. Notification history and mark-read are served by
NotificationsPage (RoutablePageMixin) in models.py.
"""

import json
import logging
from urllib.parse import urlparse

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.csrf import csrf_protect
from django.views.generic import TemplateView

from .models import (
    NOTIFICATION_PREFERENCE_MAP,
    NOTIFICATION_TYPE_CHOICES,
    PushSubscription,
    UnsubscribeToken,
)
from .services import mask_email, verify_unsubscribe_token

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Unsubscribe (no login required, token-based)
# ---------------------------------------------------------------------------


@method_decorator(csrf_protect, name="post")
class UnsubscribeView(TemplateView):
    """
    GET: Show confirmation page with masked email.
    POST: Process unsubscribe and redirect to success.
    """

    template_name = "notifications/unsubscribe.html"

    def _resolve_token(self):
        token = self.kwargs.get("token", "")
        result = verify_unsubscribe_token(token)
        return result

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        result = self._resolve_token()
        if result is not None:
            user, notification_type = result
            ctx["valid"] = True
            ctx["masked_email"] = mask_email(user.email)
            ctx["notification_type"] = notification_type
            ctx["notification_type_display"] = dict(
                NOTIFICATION_TYPE_CHOICES
            ).get(notification_type, notification_type)
            ctx["without_preference"] = (
                notification_type not in NOTIFICATION_PREFERENCE_MAP
            )
        else:
            ctx["valid"] = False
        return ctx

    def post(self, request, *args, **kwargs):
        result = self._resolve_token()
        if result is None:
            return self.get(request, *args, **kwargs)

        user, notification_type = result
        pref_field = NOTIFICATION_PREFERENCE_MAP.get(notification_type)
        if pref_field:
            setattr(user, pref_field, False)
            user.save(update_fields=[pref_field])
        else:
            UnsubscribeToken.objects.filter(
                user=user, notification_type=notification_type
            ).update(unsubscribed_at=timezone.now())
        logger.info(
            "User %s unsubscribed from %s via token", user.pk, notification_type
        )

        if not pref_field:
            # The page must not say that the account settings can undo it.
            return render(
                request,
                "notifications/unsubscribe_success.html",
                {"without_preference": True},
            )
        return redirect("notifications:unsubscribe_success")


class UnsubscribeSuccessView(TemplateView):
    """Simple success page after unsubscribe."""

    template_name = "notifications/unsubscribe_success.html"


# ---------------------------------------------------------------------------
# Push subscription management (login required, JSON)
# ---------------------------------------------------------------------------


class PushSubscribeView(LoginRequiredMixin, View):
    """
    POST: Register a new push subscription.
    Expects JSON body with endpoint, keys.p256dh, keys.auth.
    """

    def post(self, request, *args, **kwargs):
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse(
                {"error": _("Invalid JSON body")}, status=400
            )

        endpoint = data.get("endpoint", "")
        keys = data.get("keys", {})
        p256dh = keys.get("p256dh", "")
        auth = keys.get("auth", "")

        # Validate endpoint URL
        if not endpoint:
            return JsonResponse(
                {"error": _("Endpoint is required")}, status=400
            )

        parsed = urlparse(endpoint)
        if parsed.scheme not in ("https",):
            return JsonResponse(
                {"error": _("Endpoint must use HTTPS")}, status=400
            )

        if not p256dh or not auth:
            return JsonResponse(
                {"error": _("Encryption keys are required")}, status=400
            )

        sub, created = PushSubscription.objects.update_or_create(
            user=request.user,
            endpoint=endpoint,
            defaults={
                "p256dh_key": p256dh,
                "auth_key": auth,
                "is_active": True,
                "user_agent": request.META.get("HTTP_USER_AGENT", ""),
            },
        )

        return JsonResponse(
            {
                "ok": True,
                "created": created,
                "subscription_id": sub.pk,
            }
        )


class PushUnsubscribeView(LoginRequiredMixin, View):
    """
    POST: Remove a push subscription.
    Expects JSON body with endpoint.
    """

    def post(self, request, *args, **kwargs):
        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse(
                {"error": _("Invalid JSON body")}, status=400
            )

        endpoint = data.get("endpoint", "")
        if not endpoint:
            return JsonResponse(
                {"error": _("Endpoint is required")}, status=400
            )

        deleted_count, _detail = PushSubscription.objects.filter(
            user=request.user,
            endpoint=endpoint,
        ).delete()

        return JsonResponse({"ok": True, "deleted": deleted_count})
