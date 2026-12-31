"""
Notification views.

Handles unsubscribe flow (token-based, no login) and push subscription
management. Notification history and mark-read are served by
NotificationsPage (RoutablePageMixin) in models.py.
"""

import json
import logging
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse, RawPostDataException
from django.shortcuts import render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.csrf import csrf_exempt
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


@method_decorator(csrf_exempt, name="dispatch")
class UnsubscribeView(TemplateView):
    """
    Turn off one type of notification with the link of an email, without signing in.

    GET changes nothing: it asks for a confirmation. POST has no CSRF check, because
    mail programs send it without cookies (RFC 8058). The proof is the token, an HMAC
    made with SECRET_KEY that only the recipient has, and it can only unsubscribe.
    The answer is not a redirect, because mail programs do not follow it.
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

        return render(
            request,
            "notifications/unsubscribe_success.html",
            {"without_preference": not pref_field},
        )


# ---------------------------------------------------------------------------
# Push subscription management (login required, JSON)
# ---------------------------------------------------------------------------


def _read_json(request):
    """The object in the body, or None. A form with files has no body left to read."""
    try:
        data = json.loads(request.body)
    except (ValueError, RawPostDataException):
        return None
    return data if isinstance(data, dict) else None


class PushSubscribeView(LoginRequiredMixin, View):
    """
    POST: Register a new push subscription.
    Expects JSON body with endpoint, keys.p256dh, keys.auth.
    """

    def post(self, request, *args, **kwargs):
        data = _read_json(request)
        if data is None:
            return JsonResponse(
                {"error": _("Invalid JSON body")}, status=400
            )

        if settings.DEMO_SITE:  # nothing leaves a demo, see services.py
            return JsonResponse(
                {"error": _("A demo site sends no push notifications.")}, status=403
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
                # The daily cleanup counts from here when the device was already there.
                "created_at": timezone.now(),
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
        data = _read_json(request)
        if data is None:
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
