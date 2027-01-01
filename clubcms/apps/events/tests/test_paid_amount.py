"""
What was paid is compared with what was due, for example after staff change the price.

Less money confirms nothing: staff accept it or give it back.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
import stripe
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.events.guests import guest_url
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import record_payment, record_stripe_payment
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture()
def treasurer():
    user = ClubUserFactory(username="treasurer", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_eventregistration"])
    )
    return user


def to_pay(**fields):
    values = {
        "payment_provider": "stripe",
        "payment_session_id": "cs_1",
        "payment_amount": 50,
        "payment_expires_at": timezone.now() + timedelta(days=5),
        **fields,
    }
    registration = EventRegistrationFactory(
        event=EventPageFactory(title="Winter ride", base_fee=50), **values
    )
    NotificationQueue.objects.all().delete()
    return registration


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def mail_to(user):
    return NotificationQueue.objects.filter(recipient=user)


@pytest.fixture()
def pays(django_capture_on_commit_callbacks):
    def pay(registration, amount):
        with django_capture_on_commit_callbacks(execute=True):
            record_payment(
                "stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=Decimal(amount)
            )

    return pay


@pytest.fixture()
def decides(client, treasurer, django_capture_on_commit_callbacks):
    def decide(decision):
        client.force_login(treasurer)
        late = LatePayment.objects.waiting().get()
        with django_capture_on_commit_callbacks(execute=True):
            client.post(
                reverse("events_late_payments"), {"payment": late.pk, "decision": decision}
            )

    return decide


@pytest.mark.parametrize("amount", ["50", "60"])
def test_enough_money_confirms_and_the_message_says_how_much(pays, amount):
    registration = to_pay()

    pays(registration, amount)

    assert stored(registration).payment_status == "paid"
    assert stored(registration).paid_amount == Decimal(amount)
    assert f"{amount}.00 €" in mail_to(registration.user).get().body


def test_the_amount_comes_from_stripe(shop):
    registration = to_pay()
    session = stripe.StripeObject.construct_from(
        {
            "id": "cs_1",
            "payment_intent": "pi_1",
            "amount_total": 4999,
            "metadata": {
                "registration_id": str(registration.pk),
                "event_id": str(registration.event_id),
            },
        },
        "sk_test_xxx",
    )

    record_stripe_payment(session, [shop.site])

    assert stored(registration).payment_status == "pending"
    assert LatePayment.objects.get().amount == Decimal("49.99")


def test_the_amount_comes_from_the_capture(client, paypal):
    registration = to_pay(payment_provider="paypal", payment_session_id="ORDER-1")
    paypal.capture, paypal.amount = "COMPLETED", "20.00"
    client.force_login(registration.user)

    page = client.get(reverse("events:paypal_return", args=[registration.pk]), follow=True).text

    assert stored(registration).payment_status == "pending"
    assert LatePayment.objects.get().amount == 20
    assert "We have received 20.00 €, less than the amount to pay" in page


def test_too_little_money_waits_for_staff(client, pays, treasurer):
    registration = to_pay()

    pays(registration, "20")
    pays(registration, "20")  # Stripe can send it again

    assert stored(registration).payment_status == "pending"
    late = LatePayment.objects.get()
    assert (late.reason, late.amount, late.payment_id) == ("too_little", 20, "pi_1")
    assert not mail_to(registration.user).exists()
    notice = mail_to(treasurer).get()
    assert "20.00 €" in notice.body and "50.00 €" in notice.body
    client.force_login(treasurer)
    assert "50.00 €" in client.get(reverse("events_late_payments")).text


@pytest.mark.parametrize("of_a_guest", [False, True], ids=["member", "guest"])
def test_nobody_pays_again_in_the_meantime(client, pays, of_a_guest):
    registration = to_pay(**({"user": None, "email": "g@example.org"} if of_a_guest else {}))
    pays(registration, "20")
    EventRegistration.objects.update(payment_expires_at=timezone.now() - timedelta(hours=1))

    if of_a_guest:
        page = Client().get(guest_url(registration)).text
    else:
        client.force_login(registration.user)
        page = client.get(events_area_url("payment_choice", args=[registration.pk])).text

    assert "We have received 20.00 €, less than the amount to pay" in page
    assert 'name="provider"' not in page
    expire_pending_bank_transfers()
    assert not stored(registration).is_overdue


def test_staff_accept_it(pays, decides):
    registration = to_pay()
    pays(registration, "20")

    decides("kept")

    registration = stored(registration)
    assert (registration.payment_status, registration.payment_id) == ("paid", "pi_1")
    assert (registration.paid_amount, registration.payment_amount) == (20, 50)
    assert not LatePayment.objects.waiting().exists()
    assert "20.00 €" in mail_to(registration.user).get().body


def test_staff_accept_it_after_another_payment(pays, decides):
    registration = to_pay()
    pays(registration, "20")
    EventRegistration.objects.update(payment_status="paid", payment_provider="bank_transfer")

    decides("kept")

    assert stored(registration).payment_provider == "bank_transfer"
    assert not mail_to(registration.user).exists()


def test_staff_give_it_back(client, pays, decides):
    registration = to_pay()
    pays(registration, "20")

    decides("refunded")

    assert stored(registration).payment_status == "pending"
    client.force_login(registration.user)
    page = client.get(events_area_url("payment_choice", args=[registration.pk])).text
    assert 'value="stripe"' in page


def test_the_refund_is_what_was_paid(client, pays):
    """Who cancels gets back the real amount, not the price."""
    registration = to_pay()
    pays(registration, "60")
    client.force_login(registration.user)

    client.post(events_area_url("cancel", args=[registration.pk]))

    late = LatePayment.objects.get()
    assert (late.reason, late.amount) == ("cancelled", 60)


def test_a_session_that_ends_without_the_money_pays_nothing(client, monkeypatch):
    registration = to_pay()
    event = stripe.StripeObject.construct_from(
        {
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_1", "payment_status": "unpaid", "amount_total": 5000}},
        },
        "sk_test_xxx",
    )
    monkeypatch.setattr(
        "apps.events.views.stripe_lib.Webhook.construct_event", lambda *args: event
    )

    response = client.post(reverse("events:stripe_webhook"), "{}", "application/json")

    assert response.status_code == 200
    assert stored(registration).payment_status == "pending"
