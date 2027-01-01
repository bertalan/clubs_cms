"""
Views for the events app.

Provides Django views for non-HTML endpoints (JSON APIs, ICS exports,
payment webhooks/callbacks).  HTML views have been migrated to
EventsAreaPage (RoutablePageMixin in apps.website.models.pages).
"""

import hashlib
import hmac
import logging
from datetime import UTC, datetime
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
from wagtail.models import Site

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

    The same address for all the sites, on each of their domains. Each site has its own
    secret, and the one that fits the signature tells which site the message is for: nothing
    in the message, not even the domain, counts before that.
    """

    def post(self, request):
        from apps.website.models.settings import PaymentSettings

        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")
        event = None
        sites = []
        # All of them: two sites can have the same secret.
        for payment_settings in PaymentSettings.objects.select_related("site"):
            secret = payment_settings.stripe_webhook_secret
            if not secret:
                continue  # Anybody can sign with an empty secret.
            try:
                event = stripe_lib.Webhook.construct_event(request.body, sig_header, secret)
            except (ValueError, stripe_lib.SignatureVerificationError):
                continue
            sites.append(payment_settings.site)
        if not sites:
            return HttpResponse(status=400)

        session = event["data"]["object"]
        if (
            event["type"] == "checkout.session.completed"
            # Some ways to pay send the money days after the end of the session.
            and getattr(session, "payment_status", "") != "unpaid"
        ):
            from apps.events.payment import record_stripe_payment

            created = getattr(event, "created", None)
            paid_at = datetime.fromtimestamp(created, UTC) if created else None
            if not record_stripe_payment(session, sites, paid_at):
                return HttpResponse(status=503)  # Stripe tries again later.

        return HttpResponse(status=200)


# ---------------------------------------------------------------------------
# 13. PayPalReturnView — handle PayPal redirect after approval
# ---------------------------------------------------------------------------


class PayPalReturnView(LoginRequiredMixin, View):
    """
    Handle PayPal return after user approves the order.

    Captures the PayPal order and opens the page that says how it went.
    """

    def get(self, request, pk):
        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )

        from apps.events.payment import payment_settings_of, settle_paypal_order
        from apps.events.utils import events_area_url

        outcome = settle_paypal_order(registration, payment_settings_of(registration.event))
        # Without an answer the payment is being processed: nobody should pay again.
        page = "payment_cancel" if outcome == "unpaid" else "payment_success"
        return redirect(events_area_url(page, args=[pk], site=Site.find_for_request(request)))
