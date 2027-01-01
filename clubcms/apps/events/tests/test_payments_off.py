"""
A club that takes no payments online, with registrations already in progress.

The switches of Stripe and PayPal in the payment settings are the switch of the function.
"""

from unittest.mock import patch

import pytest
import stripe
from django.urls import reverse

from apps.events.utils import events_area_url

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def switched_off(events_area_page, payment_settings):
    """The club has the keys, and has just switched the online payments off."""
    payment_settings.stripe_test_enabled = False
    payment_settings.paypal_test_enabled = False
    payment_settings.save()


@pytest.fixture
def started(registration):
    def start(provider, session):
        registration.payment_provider = provider
        registration.payment_session_id = session
        registration.save()
        return registration

    return start


@pytest.mark.parametrize("provider", ["stripe", "paypal"])
def test_nobody_can_start_an_online_payment(client, user, registration, provider):
    client.force_login(user)
    url = events_area_url("payment_choice", args=[registration.pk])

    with (
        patch("apps.events.payment.create_stripe_checkout_session") as checkout,
        patch("apps.events.payment.create_paypal_order") as order,
    ):
        response = client.post(url, {"provider": provider})

    assert response.status_code == 200
    assert f'value="{provider}"' not in response.content.decode()
    assert not checkout.called and not order.called


def test_a_registration_in_progress_can_be_paid_by_bank_transfer(client, user, registration):
    client.force_login(user)
    url = events_area_url("payment_choice", args=[registration.pk])
    assert 'value="bank_transfer"' in client.get(url).content.decode()

    response = client.post(url, {"provider": "bank_transfer"})

    assert response.url == events_area_url("bank_transfer_instructions", args=[registration.pk])
    registration.refresh_from_db()
    assert registration.payment_provider == "bank_transfer"


def test_without_bank_transfer_the_member_reads_to_write_to_the_club(
    client, user, registration, payment_settings
):
    payment_settings.bank_transfer_enabled = False
    payment_settings.save()
    client.force_login(user)

    page = client.get(events_area_url("payment_choice", args=[registration.pk]))

    assert "write to the club" in page.content.decode()


def test_the_money_of_a_payment_already_started_is_written_down(client, started):
    registration = started("stripe", "cs_1")
    event = stripe.StripeObject.construct_from(
        {
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_1", "payment_intent": "pi_1"}},
        },
        "sk_test_xxx",
    )

    with patch("apps.events.views.stripe_lib.Webhook.construct_event", return_value=event):
        response = client.post(
            reverse("events:stripe_webhook"), b"{}", content_type="application/json"
        )

    assert response.status_code == 200
    registration.refresh_from_db()
    assert registration.payment_status == "paid"


def test_who_comes_back_from_paypal_has_paid_and_sees_it(client, user, started):
    registration = started("paypal", "ORDER_1")
    client.force_login(user)

    with patch(
        "apps.events.payment.capture_paypal_order",
        return_value={"status": "COMPLETED", "id": "CAP_1", "amount": 50},
    ):
        client.get(reverse("events:paypal_return", args=[registration.pk]))

    registration.refresh_from_db()
    assert registration.payment_status == "paid"
    page = client.get(events_area_url("payment_success", args=[registration.pk]))
    assert "Your payment has been received" in page.content.decode()
    mine = client.get(events_area_url("my_registrations")).content.decode()
    assert registration.event.title in mine
