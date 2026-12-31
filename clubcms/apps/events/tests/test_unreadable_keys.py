"""Payments when the site can and cannot read the saved keys of Stripe and PayPal."""

import base64
import json
from unittest.mock import patch

import httpx
import pytest
from django.test import Client
from django.urls import reverse

from apps.events import payment
from apps.events.utils import events_area_url
from apps.website.models import PaymentSettings

pytestmark = pytest.mark.django_db

NO_WAY_TO_PAY = "No way to pay is available at the moment."


@pytest.fixture
def member(events_area_page, registration):
    """Whoever registered, after the change of the key: the old sessions are over."""

    def log_in():
        client = Client()
        client.force_login(registration.user)
        return client

    return log_in


@pytest.fixture
def new_server_key(payment_settings, settings):
    settings.SECRET_KEY = "a-new-secret-key"


def saved():
    return PaymentSettings.objects.get()


# ---------------------------------------------------------------------------
# The keys that the services get
# ---------------------------------------------------------------------------


def test_stripe_gets_the_key_in_clear(payment_settings):
    with patch.object(payment, "stripe") as stripe:
        payment.configure_stripe(saved().stripe_secret_key)

    assert stripe.api_key == "sk_test_xxx"
    assert saved().stripe_webhook_secret == "whsec_test_xxx"


def test_paypal_gets_the_secret_in_clear(payment_settings, monkeypatch):
    requests = []

    def answer(request):
        requests.append(request)
        return httpx.Response(200, json={"access_token": "token"})

    real_client = httpx.Client
    monkeypatch.setattr(
        payment.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(answer), **kwargs),
    )

    assert payment.get_paypal_access_token(saved()) == "token"
    [request] = requests
    sent = base64.b64decode(request.headers["Authorization"].removeprefix("Basic "))
    assert sent == b"paypal_test_id:paypal_test_secret"


# ---------------------------------------------------------------------------
# The keys that cannot be read
# ---------------------------------------------------------------------------


def test_a_service_without_a_readable_key_is_not_offered(member, registration, new_server_key):
    client = member()
    address = events_area_url("payment_choice", args=[registration.pk])

    assert saved().available_providers == ["bank_transfer"]
    html = client.get(address).text
    assert 'value="stripe"' not in html and 'value="paypal"' not in html
    assert 'value="bank_transfer"' in html
    for provider in ["stripe", "paypal"]:
        with patch.object(payment, "stripe") as stripe:
            response = client.post(address, {"provider": provider})
        assert response.status_code == 200
        assert stripe.mock_calls == []


def test_the_member_reads_that_there_is_no_way_to_pay(member, registration, new_server_key):
    address = events_area_url("payment_choice", args=[registration.pk])
    client = member()
    assert NO_WAY_TO_PAY not in client.get(address).text

    PaymentSettings.objects.update(bank_transfer_enabled=False)

    assert NO_WAY_TO_PAY in client.get(address).text


def test_the_notice_of_stripe_is_refused_without_an_error(client, new_server_key):
    response = client.post(
        reverse("events:stripe_webhook"),
        json.dumps({"type": "checkout.session.completed"}),
        content_type="application/json",
        headers={"stripe-signature": "t=1,v1=x"},
    )

    assert response.status_code == 400


def test_the_other_pages_of_a_payment_open(member, registration, new_server_key):
    registration.payment_provider = "stripe"
    registration.payment_session_id = "cs_test"
    registration.save()

    address = events_area_url("payment_success", args=[registration.pk])
    assert member().get(address).status_code == 200

    with patch.object(payment, "stripe") as stripe:
        payment.close_stripe_checkout("cs_test")
    assert stripe.mock_calls == []

    registration.payment_provider = "paypal"
    registration.save()
    address = reverse("events:paypal_return", args=[registration.pk])
    assert member().get(address).status_code == 302
