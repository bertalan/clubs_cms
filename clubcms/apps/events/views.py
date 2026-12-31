"""
Views for the events app.

Provides Django views for non-HTML endpoints (JSON APIs, ICS exports,
payment webhooks/callbacks).  HTML views have been migrated to
EventsAreaPage (RoutablePageMixin in apps.website.models.pages).
"""

import hashlib
import hmac
import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.csrf import csrf_exempt

try:
    import stripe as stripe_lib
except ImportError:
    stripe_lib = None

from apps.events.models import EventRegistration
from apps.events.utils import favorite_events, generate_ics, one_per_event

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 8. MyEventsICSView — export all favorites as ICS feed (token auth)
# ---------------------------------------------------------------------------


def my_events_address(request):
    """The full address for the calendar app of who is signed in: a secret of that person."""
    token = _generate_user_token(request.user)
    query = urlencode({"uid": request.user.pk, "token": token})
    return request.build_absolute_uri(f"{reverse('events:my_events_ics')}?{query}")


def _generate_user_token(user):
    """
    Generate a token for ICS feed authentication.

    Uses HMAC-SHA256 with SECRET_KEY, so the token is not guessable. It is stable until
    the member replaces the address, which changes ``calendar_version``.
    """
    return _token_with(settings.SECRET_KEY, user)


def _token_with(key, user):
    text = str(user.pk)
    # Without a number: an address made before the members could replace it still works.
    if user.calendar_version:
        text += f":{user.calendar_version}"
    return hmac.new(
        key.encode(),
        text.encode(),
        hashlib.sha256,
    ).hexdigest()[:32]


def _is_user_token(user, token):
    """
    Whether the token was made with SECRET_KEY, or with an earlier value that is still in
    SECRET_KEY_FALLBACKS: a calendar app keeps its address for years.
    """
    keys = [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    # A list, so all the keys are compared: the time does not say which one was right.
    return any([
        hmac.compare_digest(token.encode(), _token_with(key, user).encode()) for key in keys
    ])


class MyEventsICSView(View):
    """
    Export all of a user's favorite events as an ICS calendar feed.

    Authentication is via a token query parameter so that calendar
    apps can subscribe without a session cookie.

    Usage: /events/my-events/calendar.ics?uid=<user_pk>&token=<token>
    """

    def get(self, request):
        # Authenticate via token
        uid = request.GET.get("uid")
        token = request.GET.get("token")

        if not uid or not token:
            # Fall back to session auth
            if not request.user.is_authenticated:
                raise Http404
            user = request.user
        else:
            from django.contrib.auth import get_user_model

            User = get_user_model()
            try:
                # A closed account cannot sign in, so its calendar stops too.
                user = User.objects.get(pk=uid, is_active=True)
            except (User.DoesNotExist, ValueError):
                raise Http404

            if not _is_user_token(user, token):
                raise Http404
            # The privacy settings of the events are checked against the owner.
            request.user = user

        ics_content = generate_ics(favorite_events(user, request))
        response = HttpResponse(ics_content, content_type="text/calendar")
        response["Content-Disposition"] = 'inline; filename="my-events.ics"'
        return response


# ---------------------------------------------------------------------------
# 9. AllEventsICSView — public calendar feed with all upcoming events
# ---------------------------------------------------------------------------


class AllEventsICSView(View):
    """
    Public ICS feed of all upcoming events.

    No authentication required — only exposes public event data.
    """

    def get(self, request):
        from apps.website.models.pages import EventDetailPage

        events = (
            EventDetailPage.objects.live()
            .public()
            .filter(start_date__gte=timezone.now())
            .order_by("start_date")
        )

        cal_name = str(_("All Upcoming Events"))
        ics_content = generate_ics(
            one_per_event(events, get_language()), cal_name=cal_name
        )
        response = HttpResponse(ics_content, content_type="text/calendar")
        response["Content-Disposition"] = 'inline; filename="events.ics"'
        return response


# ---------------------------------------------------------------------------
# StripeWebhookView — handle Stripe webhook events
# ---------------------------------------------------------------------------


@method_decorator(csrf_exempt, name="dispatch")
class StripeWebhookView(View):
    """
    Handle Stripe webhook events.

    Verifies the webhook signature and writes down the payment of each
    checkout.session.completed event.
    """

    def post(self, request):
        from apps.website.models.settings import PaymentSettings
        from wagtail.models import Site

        payload = request.body
        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")

        site = Site.objects.filter(is_default_site=True).first()
        if not site:
            return HttpResponse(status=400)

        payment_settings = PaymentSettings.for_site(site)

        if not payment_settings.stripe_webhook_secret:
            return HttpResponse(status=400)

        try:
            event = stripe_lib.Webhook.construct_event(
                payload, sig_header, payment_settings.stripe_webhook_secret
            )
        except (ValueError, stripe_lib.SignatureVerificationError):
            return HttpResponse(status=400)

        if event["type"] == "checkout.session.completed":
            from apps.events.payment import record_stripe_payment

            record_stripe_payment(event["data"]["object"])

        return HttpResponse(status=200)


# ---------------------------------------------------------------------------
# 13. PayPalReturnView — handle PayPal redirect after approval
# ---------------------------------------------------------------------------


class PayPalReturnView(LoginRequiredMixin, View):
    """
    Handle PayPal return after user approves the order.

    Captures the PayPal order and redirects to EventsAreaPage
    on success, or payment cancel on failure.
    """

    def get(self, request, pk):
        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )

        from apps.events.payment import (
            capture_paypal_order,
            is_online,
            record_payment,
        )
        from apps.events.utils import events_area_url

        if registration.payment_status == "paid":
            return redirect(events_area_url("payment_success", args=[pk]))

        if (
            registration.payment_provider != "paypal"
            or not registration.payment_session_id
            or not registration.holds_seats
            or not is_online(registration.event)
        ):
            # The money moves only with the capture: nothing to give back.
            return redirect(events_area_url("payment_cancel", args=[pk]))

        from apps.website.models.settings import PaymentSettings

        payment_settings = PaymentSettings.for_request(request)

        try:
            capture_result = capture_paypal_order(
                registration.payment_session_id, payment_settings
            )
            if capture_result["status"] == "COMPLETED":
                record_payment(
                    "paypal",
                    registration.payment_session_id,
                    capture_result["id"],
                    registration_pk=registration.pk,
                    amount=registration.payment_amount,
                    event_title=registration.event.title,
                )
                return redirect(
                    events_area_url("payment_success", args=[pk])
                )
        except Exception:
            logger.exception(
                "PayPal capture failed for registration %s", pk
            )

        return redirect(events_area_url("payment_cancel", args=[pk]))
