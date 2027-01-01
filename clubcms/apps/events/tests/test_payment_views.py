"""
Integration tests for payment views.

Uses Django test client + database fixtures. All external API calls
(Stripe, PayPal/httpx) are mocked.
"""

import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.events.models import EventRegistration
from apps.events.tests.conftest import _create_event_page
from apps.events.utils import events_area_url

User = get_user_model()

try:
    import stripe  # noqa: F401

    HAS_STRIPE = True
except ImportError:
    HAS_STRIPE = False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _events_area(events_area_page):
    """EventsAreaPage for URL resolution (fixture in conftest.py)."""
    return events_area_page


@pytest.fixture
def auth_client(user):
    client = Client()
    client.login(username="paytest", password="testpass123456")
    return client


def test_the_name_of_a_way_to_pay_is_above_its_description():
    """As two columns they were too narrow on a phone: in German the text left the box."""
    ways = ["stripe", "paypal", "bank_transfer"]
    html = render_to_string("events/includes/choose_payment.html", {"available_providers": ways})
    buttons = BeautifulSoup(html, "html.parser").select("button")

    assert [button["value"] for button in buttons] == ways
    for button in buttons:
        icon, text = button.find_all(recursive=False)
        assert icon.name == "svg"
        assert [part["class"] for part in text.find_all(recursive=False)] == [
            ["page-payment__provider-name"],
            ["page-payment__provider-desc"],
        ]


# ---------------------------------------------------------------------------
# PaymentChoiceView GET
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentChoiceViewGET:
    """Tests for PaymentChoiceView GET requests."""

    def test_renders_available_providers(
        self, auth_client, registration, payment_settings
    ):
        """GET renders the payment choice page with providers."""
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.get(url)
        assert response.status_code == 200

    def test_redirects_if_already_paid(
        self, auth_client, registration, payment_settings
    ):
        """GET redirects to my_registrations if already paid."""
        registration.payment_status = "paid"
        registration.save(update_fields=["payment_status"])
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.get(url)
        assert response.status_code == 302

    def test_404_for_other_users_registration(
        self, db, registration, payment_settings
    ):
        """GET returns 404 for another user's registration."""
        other = User.objects.create_user(
            username="other", password="testpass123456"
        )
        client = Client()
        client.login(username="other", password="testpass123456")
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = client.get(url)
        assert response.status_code == 404

    def test_requires_login(self, db, registration, payment_settings):
        """GET redirects to login for unauthenticated users."""
        client = Client()
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = client.get(url)
        assert response.status_code == 302
        assert "/accounts/login/" in response.url or "/login/" in response.url


# ---------------------------------------------------------------------------
# PaymentChoiceView POST — Stripe
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentChoiceViewPOSTStripe:
    """Tests for Stripe payment flow through PaymentChoiceView."""

    @patch("apps.events.payment.stripe")
    def test_stripe_redirects_to_checkout(
        self, mock_stripe, auth_client, registration, payment_settings
    ):
        """POST with provider=stripe creates session and redirects."""
        mock_session = MagicMock()
        mock_session.id = "cs_test_abc"
        mock_session.url = "https://checkout.stripe.com/pay/cs_test_abc"
        mock_stripe.checkout.Session.create.return_value = mock_session

        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.post(url, {"provider": "stripe"})

        assert response.status_code == 302
        assert "checkout.stripe.com" in response.url

        registration.refresh_from_db()
        assert registration.payment_session_id == "cs_test_abc"
        assert registration.payment_provider == "stripe"

    @patch(
        "apps.events.payment.create_stripe_checkout_session",
        side_effect=Exception("Stripe error"),
    )
    def test_stripe_error_rerenders_with_error(
        self, mock_create, auth_client, registration, payment_settings
    ):
        """Stripe failure re-renders the page with an error message."""
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.post(url, {"provider": "stripe"})

        assert response.status_code == 200


# ---------------------------------------------------------------------------
# PaymentChoiceView POST — PayPal
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentChoiceViewPOSTPayPal:
    """Tests for PayPal payment flow through PaymentChoiceView."""

    @patch("apps.events.payment.get_paypal_access_token", return_value="TOKEN")
    @patch("apps.events.payment.httpx.Client")
    def test_paypal_redirects_to_approval(
        self,
        mock_client_cls,
        mock_token,
        auth_client,
        registration,
        payment_settings,
    ):
        """POST with provider=paypal creates order and redirects."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "id": "ORDER_PP_123",
            "links": [
                {
                    "rel": "payer-action",
                    "href": "https://www.paypal.com/checkoutnow?token=ORDER_PP_123",
                }
            ],
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client

        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.post(url, {"provider": "paypal"})

        assert response.status_code == 302
        assert "paypal.com" in response.url

        registration.refresh_from_db()
        assert registration.payment_session_id == "ORDER_PP_123"
        assert registration.payment_provider == "paypal"

    @patch(
        "apps.events.payment.create_paypal_order",
        side_effect=Exception("PayPal error"),
    )
    def test_paypal_error_rerenders_with_error(
        self, mock_create, auth_client, registration, payment_settings
    ):
        """PayPal failure re-renders the page with an error message."""
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        response = auth_client.post(url, {"provider": "paypal"})

        assert response.status_code == 200


# ---------------------------------------------------------------------------
# PaymentChoiceView POST — Bank Transfer
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentChoiceViewPOSTBankTransfer:
    """Tests for bank transfer flow through PaymentChoiceView."""

    @patch("apps.website.models.pages.EventsAreaPage._setup_bank_transfer")
    def test_bank_transfer_calls_setup(
        self, mock_setup, auth_client, registration, payment_settings
    ):
        """POST with provider=bank_transfer calls _setup_bank_transfer."""
        from django.http import HttpResponseRedirect

        mock_setup.return_value = HttpResponseRedirect("/mocked/")
        url = events_area_url("payment_choice", args=[str(registration.pk)])
        auth_client.post(url, {"provider": "bank_transfer"})
        mock_setup.assert_called_once()


# ---------------------------------------------------------------------------
# StripeWebhookView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.skipif(not HAS_STRIPE, reason="stripe package not installed")
class TestStripeWebhookView:
    """Tests for StripeWebhookView."""

    @patch("apps.events.views.stripe_lib.Webhook.construct_event")
    def test_valid_webhook_updates_payment(
        self, mock_construct, client, payment_settings
    ):
        """Valid webhook with checkout.session.completed marks registration paid."""
        user = User.objects.create_user(
            username="webhookuser", password="testpass123456"
        )
        event = _create_event_page(slug="webhook-event")
        with patch("apps.notifications.services.create_notification"):
            reg = EventRegistration.objects.create(
                event=event,
                user=user,
                payment_amount=Decimal("50.00"),
                payment_session_id="cs_test_webhook",
                payment_provider="stripe",
                payment_status="pending",
            )

        # construct_event returns a StripeObject (not a dict) since stripe 15.
        import stripe

        mock_construct.return_value = stripe.StripeObject.construct_from(
            {
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_test_webhook",
                        "payment_intent": "pi_test_123",
                    }
                },
            },
            "sk_test_xxx",
        )

        url = reverse("events:stripe_webhook")
        response = client.post(
            url,
            data=json.dumps({"fake": "payload"}),
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="test_sig_xxx",
        )

        assert response.status_code == 200
        reg.refresh_from_db()
        assert reg.payment_status == "paid"
        assert reg.payment_id == "pi_test_123"

    @patch("apps.events.views.stripe_lib.Webhook.construct_event")
    def test_invalid_signature_returns_400(
        self, mock_construct, client, payment_settings
    ):
        """Invalid Stripe signature returns 400."""
        mock_construct.side_effect = ValueError("Invalid payload")

        url = reverse("events:stripe_webhook")
        response = client.post(
            url,
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="invalid_sig",
        )

        assert response.status_code == 400

    def test_no_csrf_required(self, client, payment_settings):
        """Webhook endpoint does not require CSRF token."""
        url = reverse("events:stripe_webhook")
        response = client.post(
            url, data=b"{}", content_type="application/json"
        )
        # Should not get 403 Forbidden (CSRF)
        assert response.status_code != 403

    @patch("apps.events.views.stripe_lib.Webhook.construct_event")
    def test_ignores_unknown_event_types(
        self, mock_construct, client, payment_settings
    ):
        """Non-checkout.session.completed events return 200 without processing."""
        mock_construct.return_value = {
            "type": "payment_intent.succeeded",
            "data": {"object": {"id": "pi_test_xxx"}},
        }

        url = reverse("events:stripe_webhook")
        response = client.post(
            url,
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="sig",
        )

        assert response.status_code == 200


# ---------------------------------------------------------------------------
# PayPalReturnView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPayPalReturnView:
    """Tests for PayPalReturnView."""

    @patch("apps.events.payment.capture_paypal_order")
    def test_successful_capture_redirects_to_success(
        self, mock_capture, auth_client, registration, payment_settings
    ):
        """Successful capture marks registration paid and redirects to success."""
        registration.payment_provider = "paypal"
        registration.payment_session_id = "ORDER_RETURN_123"
        registration.save(
            update_fields=["payment_provider", "payment_session_id"]
        )

        mock_capture.return_value = {"status": "COMPLETED", "id": "CAP_456", "amount": 50}

        url = reverse("events:paypal_return", args=[registration.pk])
        response = auth_client.get(url)

        assert response.status_code == 302
        expected = events_area_url("payment_success", args=[str(registration.pk)])
        assert response.url == expected

        registration.refresh_from_db()
        assert registration.payment_status == "paid"
        assert registration.payment_id == "CAP_456"

    @patch("apps.events.payment.capture_paypal_order")
    def test_refused_capture_redirects_to_cancel(
        self, mock_capture, auth_client, registration, payment_settings
    ):
        """PayPal answers that it took nothing: the person can try again."""
        registration.payment_provider = "paypal"
        registration.payment_session_id = "ORDER_FAIL"
        registration.save(
            update_fields=["payment_provider", "payment_session_id"]
        )

        mock_capture.return_value = {"status": "REFUSED", "id": "", "amount": None}

        url = reverse("events:paypal_return", args=[registration.pk])
        response = auth_client.get(url)

        assert response.status_code == 302
        expected = events_area_url("payment_cancel", args=[str(registration.pk)])
        assert response.url == expected

    def test_already_paid_redirects_to_success(
        self, auth_client, registration, payment_settings
    ):
        """Already-paid registration redirects to success."""
        registration.payment_provider = "paypal"
        registration.payment_session_id = "ORDER_PAID"
        registration.payment_status = "paid"
        registration.save(
            update_fields=[
                "payment_provider",
                "payment_session_id",
                "payment_status",
            ]
        )

        url = reverse("events:paypal_return", args=[registration.pk])
        response = auth_client.get(url)

        assert response.status_code == 302
        expected = events_area_url("payment_success", args=[str(registration.pk)])
        assert response.url == expected

    def test_non_paypal_registration_redirects_to_cancel(
        self, auth_client, registration, payment_settings
    ):
        """Non-PayPal registration redirects to cancel page."""
        registration.payment_provider = "stripe"
        registration.save(update_fields=["payment_provider"])

        url = reverse("events:paypal_return", args=[registration.pk])
        response = auth_client.get(url)

        assert response.status_code == 302
        expected = events_area_url("payment_cancel", args=[str(registration.pk)])
        assert response.url == expected


# ---------------------------------------------------------------------------
# PaymentSuccessView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentSuccessView:
    """Tests for PaymentSuccessView."""

    def test_renders_for_paid_registration(
        self, auth_client, registration, payment_settings
    ):
        """Success page renders for paid registration."""
        registration.payment_status = "paid"
        registration.save(update_fields=["payment_status"])

        url = events_area_url("payment_success", args=[str(registration.pk)])
        response = auth_client.get(url)

        assert response.status_code == 200

    def test_renders_for_pending_registration(
        self, auth_client, registration, payment_settings
    ):
        """Success page renders even if webhook hasn't arrived yet."""
        url = events_area_url("payment_success", args=[str(registration.pk)])
        response = auth_client.get(url)
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# PaymentCancelView
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPaymentCancelView:
    """Tests for PaymentCancelView."""

    def test_renders_cancel_page(
        self, auth_client, registration, payment_settings
    ):
        """Cancel page renders correctly."""
        url = events_area_url("payment_cancel", args=[str(registration.pk)])
        response = auth_client.get(url)
        assert response.status_code == 200

    def test_requires_login(self, db, registration, payment_settings):
        """Cancel page redirects unauthenticated users."""
        client = Client()
        url = events_area_url("payment_cancel", args=[str(registration.pk)])
        response = client.get(url)
        assert response.status_code == 302
