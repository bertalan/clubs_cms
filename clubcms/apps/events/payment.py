"""
Payment service layer for the events app.

Provides payment reference generation for bank transfers,
Stripe Checkout Session management, and PayPal Orders API
integration via httpx.
"""

import hashlib
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q

import httpx

try:
    import stripe
except ImportError:
    stripe = None

from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override

from apps.events.models import EventRegistration, LatePayment
from apps.events.signals import send_guest_email
from apps.events.utils import events_area_url
from apps.notifications import services

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Money that has arrived
# ---------------------------------------------------------------------------


def record_payment(
    provider, session_id, payment_id, *, registration_pk=None, amount=None, event_title=""
):
    """
    Write down a payment that a provider has taken. The only way in for all of them.

    The registration that waits for it becomes paid. A payment never changes who has a
    place: if there is no place for it, staff find it in a list and get a notice. The
    same payment can be reported more than once.
    """
    with transaction.atomic():
        registration = (
            EventRegistration.objects.select_for_update().filter(pk=registration_pk).first()
        )
        if registration is None:
            reason = "unknown"
        elif registration.payment_status in ("paid", "refunded"):
            if payment_id:
                known = registration.payment_id == payment_id
            else:
                known = registration.payment_session_id == session_id
            if known:
                return
            reason = "paid"
        else:
            registration.payment_status = "paid"
            registration.payment_provider = provider
            registration.payment_session_id = session_id
            registration.payment_id = payment_id
            registration.save(
                update_fields=[
                    "payment_status",
                    "payment_provider",
                    "payment_session_id",
                    "payment_id",
                ]
            )
            if not registration.holds_seats:
                reason = "no_place"
            elif not is_online(registration.event):
                reason = "offline"
            else:
                transaction.on_commit(lambda: tell_payment_arrived(registration, amount))
                return

        late, created = LatePayment.objects.get_or_create(
            provider=provider,
            session_id=session_id,
            defaults={
                "payment_id": payment_id,
                "amount": amount or (registration and registration.payment_amount),
                "registration": registration,
                "event_title": (registration.event.title if registration else event_title)[:255],
                "reason": reason,
            },
        )
    if created:
        logger.warning("Payment %s needs a decision of the staff: %s", late, reason)
        try:
            tell_staff_about_payment(late)
        except Exception:
            # The payment is safe, and the hourly job tells staff.
            logger.exception("Failed to tell staff about payment %s", late)


def tell_payment_arrived(registration, amount=None):
    """
    Tell the person that the money is here and the place is sure.

    For a registration that has just become paid, after the commit. It says nothing if
    that is not true: nothing was paid, there is no place, the event is offline or over.
    """
    try:
        event = registration.event
        amount = amount or registration.payment_amount
        if (
            registration.payment_provider == "free"
            or amount <= 0
            or not registration.holds_seats
            or not is_online(event)
            or event.original.start_date <= timezone.now()
            or services.notifications_are_paused()
        ):
            return
        if not registration.user:
            with override(event.locale.language_code):
                send_guest_email(registration, paid_amount=amount)
            return

        def body():
            text = _(
                "We have received your payment of {amount} € for {event}. Your place on "
                "{date} is confirmed."
            ).format(
                amount=number_format(amount, decimal_pos=2),
                event=event.title,
                date=date_format(
                    timezone.localtime(event.original.start_date), "DATETIME_FORMAT"
                ),
            )
            if not registration.payment_reference:
                return text
            reference = _("Payment reference: {ref}").format(ref=registration.payment_reference)
            return f"{text} {reference}"

        services.create_notification(
            notification_type="payment_confirmed",
            title=lambda: _("Payment received: {event}").format(event=event.title),
            body=body,
            url=event.url or "",
            recipients=[registration.user],
            channels=["email"],
            content_object=registration,
        )
    except Exception:
        logger.exception("Failed to announce the payment of registration %s", registration.pk)


def tell_staff_about_payment(late):
    from apps.events.staff import tell_staff

    return tell_staff(
        late,
        title=lambda: _("Payment to check: {event}").format(event=late.event_title or "-"),
        body=lambda: _(
            "A payment has arrived through {provider} with ID {id}. {reason} No place "
            "was given for it: refund it, or decide what to do with it."
        ).format(
            provider=late.get_provider_display(),
            id=late.payment_id or late.session_id,
            reason=late.get_reason_display(),
        ),
        url=reverse("events_late_payments"),
    )


def is_online(event):
    """Whether the event can be seen in at least one language."""
    versions = type(event).objects.filter(translation_key=event.translation_key)
    return versions.live().exists()


# ---------------------------------------------------------------------------
# Bank transfer
# ---------------------------------------------------------------------------


def generate_payment_reference(registration):
    """
    Generate a unique payment reference for bank transfers.

    Format: EVT-{event_pk:05d}-{hash:4}
    Example: EVT-00042-A7B3
    """
    hash_part = hashlib.sha256(
        str(registration.pk).encode()
    ).hexdigest()[:4].upper()
    return f"EVT-{registration.event_id:05d}-{hash_part}"


def last_moment_for_transfer(event):
    """A transfer takes days: the one for this event must arrive the day before."""
    return event.original.start_date - timedelta(days=1)


def is_late_for_transfer(event):
    """Nobody can start a transfer now. Those started before keep their deadline."""
    return last_moment_for_transfer(event) < timezone.now()


def start_bank_transfer(registration, payment_settings):
    """
    The registration waits for a transfer: write down its reference and its deadline.

    Returns False, and writes nothing, if it is too late for a transfer.
    """
    event = registration.event
    if is_late_for_transfer(event):
        return False
    expires_at = timezone.now() + timedelta(days=payment_settings.bank_transfer_expiry_days or 5)
    expires_at = min(expires_at, last_moment_for_transfer(event))

    registration.payment_provider = "bank_transfer"
    registration.payment_reference = generate_payment_reference(registration)
    registration.payment_expires_at = expires_at
    registration.save(
        update_fields=["payment_provider", "payment_reference", "payment_expires_at"]
    )
    return True


# ---------------------------------------------------------------------------
# Stripe Checkout
# ---------------------------------------------------------------------------


def configure_stripe(secret_key):
    """Set the Stripe key and the pinned API version (settings.STRIPE_API_VERSION)."""
    if stripe is None:
        raise RuntimeError("stripe package is not installed")
    stripe.api_key = secret_key
    stripe.api_version = settings.STRIPE_API_VERSION


def create_stripe_checkout_session(registration, payment_settings, request):
    """
    Create a Stripe Checkout Session and return the session URL.

    Args:
        registration: EventRegistration instance (must have payment_amount > 0).
        payment_settings: PaymentSettings instance (must have stripe_enabled=True).
        request: Django HttpRequest (for building absolute URLs).

    Returns:
        str: The Stripe Checkout Session URL for redirect.

    Raises:
        stripe.StripeError: On Stripe API failure.
        RuntimeError: If stripe library is not installed.
    """
    if stripe is None:
        raise RuntimeError("stripe package is not installed")

    configure_stripe(payment_settings.stripe_secret_key)

    success_url = request.build_absolute_uri(
        events_area_url("payment_success", args=[registration.pk])
    ) + "?session_id={CHECKOUT_SESSION_ID}"
    cancel_url = request.build_absolute_uri(
        events_area_url("payment_cancel", args=[registration.pk])
    )

    session = stripe.checkout.Session.create(
        allowed_payment_method_types=["card"],
        line_items=[
            {
                "price_data": {
                    "currency": "eur",
                    "product_data": {
                        "name": registration.event.title,
                    },
                    "unit_amount": int(registration.payment_amount * 100),
                },
                "quantity": 1,
            }
        ],
        mode="payment",
        success_url=success_url,
        cancel_url=cancel_url,
        client_reference_id=str(registration.pk),
        metadata={
            "registration_id": str(registration.pk),
            "event_id": str(registration.event_id),
            # For staff, if the page is deleted before the payment. Stripe takes 500
            # characters.
            "event": registration.event.title[:255],
        },
    )

    registration.payment_session_id = session.id
    registration.payment_provider = "stripe"
    registration.save(update_fields=["payment_session_id", "payment_provider"])

    return session.url


def record_stripe_payment(session):
    """
    Write down a paid Checkout Session, as the webhook or Stripe itself describes it.

    A person can open more than one session for a registration, for example in two
    tabs, and the registration remembers only the last one.
    """
    # StripeObject has no .get() since stripe 15
    metadata = getattr(session, "metadata", None)
    registration_id = str(getattr(metadata, "registration_id", ""))
    event_id = str(getattr(metadata, "event_id", ""))
    # Another shop can share the account of Stripe.
    is_ours = registration_id.isdigit() and event_id.isdigit()

    same_session = Q(payment_session_id=session.id)
    registration = None
    if is_ours:
        registration = EventRegistration.objects.filter(
            same_session | Q(event_id=event_id), pk=registration_id
        ).first()
    if registration is None:
        registration = EventRegistration.objects.filter(same_session).order_by("pk").first()
    if registration is None and not is_ours:
        logger.warning("Stripe: no registration found for session %s", session.id)
        return

    cents = getattr(session, "amount_total", None)
    record_payment(
        "stripe",
        session.id,
        getattr(session, "payment_intent", None) or "",
        registration_pk=registration and registration.pk,
        amount=Decimal(cents) / 100 if cents else None,
        event_title=str(getattr(metadata, "event", "")),
    )


def close_stripe_checkout(session_id):
    """Job: nobody can pay in this session any more. It may have ended by itself."""
    from wagtail.models import Site

    from apps.website.models.settings import PaymentSettings

    payment_settings = PaymentSettings.for_site(Site.objects.get(is_default_site=True))
    if not payment_settings.stripe_secret_key:
        return
    try:
        configure_stripe(payment_settings.stripe_secret_key)
        stripe.checkout.Session.expire(session_id)
    except Exception as error:
        logger.info("Session %s was not closed: %s", session_id, type(error).__name__)


# ---------------------------------------------------------------------------
# PayPal Orders API (via httpx)
# ---------------------------------------------------------------------------


def get_paypal_access_token(payment_settings):
    """
    Obtain a PayPal OAuth2 access token using client credentials.

    Args:
        payment_settings: PaymentSettings instance.

    Returns:
        str: Bearer access token.

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
    """
    with httpx.Client(timeout=30) as client:
        response = client.post(
            f"{payment_settings.paypal_base_url}/v1/oauth2/token",
            auth=(payment_settings.paypal_client_id, payment_settings.paypal_secret),
            data={"grant_type": "client_credentials"},
            headers={"Accept": "application/json"},
        )
        response.raise_for_status()
        return response.json()["access_token"]


def create_paypal_order(registration, payment_settings, request):
    """
    Create a PayPal order and return (order_id, approval_url).

    Args:
        registration: EventRegistration instance.
        payment_settings: PaymentSettings instance.
        request: Django HttpRequest.

    Returns:
        tuple[str, str]: (order_id, approval_url).

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
        ValueError: If no approval link found in response.
    """
    access_token = get_paypal_access_token(payment_settings)

    return_url = request.build_absolute_uri(
        reverse("events:paypal_return", args=[registration.pk])
    )
    cancel_url = request.build_absolute_uri(
        events_area_url("payment_cancel", args=[registration.pk])
    )

    order_body = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": str(registration.pk),
                "description": registration.event.title[:127],
                "amount": {
                    "currency_code": "EUR",
                    "value": f"{registration.payment_amount:.2f}",
                },
            }
        ],
        "payment_source": {
            "paypal": {
                "experience_context": {
                    "return_url": return_url,
                    "cancel_url": cancel_url,
                    "user_action": "PAY_NOW",
                }
            }
        },
    }

    with httpx.Client(timeout=30) as client:
        response = client.post(
            f"{payment_settings.paypal_base_url}/v2/checkout/orders",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=order_body,
        )
        response.raise_for_status()
        data = response.json()

    order_id = data["id"]

    # Find the approval URL from response links
    approval_url = None
    for link in data.get("links", []):
        if link.get("rel") == "payer-action":
            approval_url = link["href"]
            break

    if not approval_url:
        raise ValueError(
            f"No payer-action link found in PayPal order response: {data}"
        )

    registration.payment_session_id = order_id
    registration.payment_provider = "paypal"
    registration.save(update_fields=["payment_session_id", "payment_provider"])

    return order_id, approval_url


def capture_paypal_order(order_id, payment_settings):
    """
    Capture a previously approved PayPal order.

    If the answer does not say what happened, or the order was already captured, the
    order itself does: the money may have moved.

    Args:
        order_id: PayPal order ID string.
        payment_settings: PaymentSettings instance.

    Returns:
        dict: With 'status' and 'id' keys.

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
    """
    access_token = get_paypal_access_token(payment_settings)

    with httpx.Client(timeout=30) as client:
        order_url = f"{payment_settings.paypal_base_url}/v2/checkout/orders/{order_id}"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        try:
            response = client.post(f"{order_url}/capture", headers=headers, content=b"")
            response.raise_for_status()
        except (httpx.TransportError, httpx.HTTPStatusError) as error:
            logger.warning(
                "PayPal did not confirm the capture of order %s: %s",
                order_id,
                type(error).__name__,
            )
            response = client.get(order_url, headers=headers)
            response.raise_for_status()
        data = response.json()

    capture_id = ""
    try:
        capture_id = data["purchase_units"][0]["payments"]["captures"][0]["id"]
    except (KeyError, IndexError):
        logger.warning("Could not extract capture ID from PayPal response: %s", data)

    return {
        "status": data.get("status", ""),
        "id": capture_id,
    }
