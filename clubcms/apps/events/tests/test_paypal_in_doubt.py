"""
PayPal does not say if the money has moved.

Nobody pays twice, staff find the order, and the site asks again.
"""

from unittest.mock import patch

import httpx
import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.events.models import EventRegistration, LatePayment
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


@pytest.fixture()
def registration():
    registration = EventRegistrationFactory(
        event=EventPageFactory(title="Winter ride", base_fee=50),
        payment_provider="paypal",
        payment_session_id="ORDER-1",
        payment_amount=50,
    )
    NotificationQueue.objects.all().delete()
    return registration


class PayPal:
    """Answers like PayPal, and remembers what the site asked."""

    def __init__(self):
        self.asked = []
        self.capture = self.order = None

    def __call__(self, request):
        if request.url.path == "/v1/oauth2/token":
            return httpx.Response(200, json={"access_token": "TOKEN"})
        self.asked.append("capture" if request.method == "POST" else "order")
        status = self.capture if request.method == "POST" else self.order
        if status is None:
            raise httpx.ReadTimeout("slow")
        captures = [{"id": "CAP-1"}] if status == "COMPLETED" else []
        return httpx.Response(
            200,
            json={
                "status": status,
                "payer": {"email_address": "payer@example.org"},
                "purchase_units": [{"payments": {"captures": captures}}],
            },
        )


@pytest.fixture()
def paypal(monkeypatch):
    paypal = PayPal()
    client_class = httpx.Client
    monkeypatch.setattr(
        "apps.events.payment.httpx.Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(paypal)),
    )
    return paypal


def come_back(client, registration):
    client.force_login(registration.user)
    return client.get(reverse("events:paypal_return", args=[registration.pk]))


def state(registration):
    registration = EventRegistration.objects.get(pk=registration.pk)
    return registration.status, registration.payment_status, registration.payment_id


def mail_to(user):
    return NotificationQueue.objects.filter(recipient=user)


def test_without_an_answer_the_payment_stays_in_doubt(client, registration, paypal, treasurer):
    response = come_back(client, registration)

    assert response.url == events_area_url("payment_success", args=[registration.pk])
    assert "Your payment is being processed" in client.get(response.url).text
    late = LatePayment.objects.get()
    assert (late.provider, late.session_id, late.reason) == ("paypal", "ORDER-1", "unverified")
    assert (late.registration, late.amount, late.event_title) == (registration, 50, "Winter ride")
    assert state(registration) == ("registered", "pending", "")


def test_nobody_pays_again_while_it_is_in_doubt(client, registration, paypal):
    come_back(client, registration)
    url = events_area_url("payment_choice", args=[registration.pk])

    page = client.get(url).text

    assert "please do not pay again" in page
    assert 'name="provider"' not in page
    with patch("apps.events.payment.create_stripe_checkout_session") as create:
        client.post(url, {"provider": "stripe"})
    create.assert_not_called()


@pytest.mark.parametrize("answer", ["CREATED", "APPROVED"])
def test_a_clear_no_lets_the_person_try_again(client, registration, paypal, answer):
    paypal.order = answer

    response = come_back(client, registration)

    assert response.url == events_area_url("payment_cancel", args=[registration.pk])
    assert not LatePayment.objects.exists()


def test_the_log_has_nothing_about_the_payer(client, registration, paypal, caplog):
    paypal.order = "APPROVED"

    come_back(client, registration)

    assert "ORDER-1" in caplog.text
    assert "payer@example.org" not in caplog.text


@pytest.mark.parametrize("answer", ["COMPLETED", "APPROVED", None])
def test_the_page_can_be_opened_again(client, registration, paypal, answer):
    come_back(client, registration)
    paypal.capture = answer
    paypal.order = answer

    come_back(client, registration)

    expected = {"COMPLETED": ("paid", 0), "APPROVED": ("pending", 0), None: ("pending", 1)}
    assert (state(registration)[1], LatePayment.objects.count()) == expected[answer]


# ---------------------------------------------------------------------------
# The hourly job
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("capture", ["COMPLETED", None])
def test_the_job_takes_what_the_person_approved(
    client, registration, paypal, treasurer, capture, django_capture_on_commit_callbacks
):
    """Also if PayPal had already moved the money: then only the order says it."""
    come_back(client, registration)
    paypal.capture, paypal.order = capture, "COMPLETED"

    with django_capture_on_commit_callbacks(execute=True):
        expire_pending_bank_transfers()

    assert state(registration) == ("registered", "paid", "CAP-1")
    assert not LatePayment.objects.exists()
    assert mail_to(registration.user).get().notification_type == "payment_confirmed"
    assert not mail_to(treasurer).exists()


def test_the_job_tells_the_person_that_nothing_was_paid(client, registration, paypal, treasurer):
    come_back(client, registration)
    paypal.order = "APPROVED"

    expire_pending_bank_transfers()

    assert state(registration)[1] == "pending"
    assert not LatePayment.objects.exists()
    notice = mail_to(registration.user).get()
    assert notice.title == "Payment not received: Winter ride"
    assert notice.url == events_area_url("payment_choice", args=[registration.pk])
    assert not mail_to(treasurer).exists()
    assert 'value="paypal"' in client.get(notice.url).text


def test_staff_hear_once_when_paypal_stays_silent(client, registration, paypal, treasurer):
    come_back(client, registration)

    for _hour in range(3):
        expire_pending_bank_transfers()

    assert LatePayment.objects.waiting().count() == 1
    notice = mail_to(treasurer).get()
    assert notice.title == "Payment to check: Winter ride"
    assert "ORDER-1" in notice.body
    assert notice.url == reverse("events_late_payments")


@pytest.mark.parametrize(
    "change",
    [
        {"status": "cancelled"},
        {"payment_provider": "bank_transfer"},
        {"payment_session_id": "ORDER-2"},
        {"payment_status": "paid", "payment_provider": "bank_transfer"},
    ],
    ids=["cancelled", "another way", "another order", "paid"],
)
def test_the_site_moves_no_money_that_nobody_waits_for(client, registration, paypal, change):
    come_back(client, registration)
    EventRegistration.objects.filter(pk=registration.pk).update(**change)
    paypal.asked.clear()
    paypal.capture, paypal.order = "COMPLETED", "APPROVED"

    expire_pending_bank_transfers()

    assert paypal.asked == ["order"]
    assert not LatePayment.objects.filter(reason="unverified").exists()
    assert not mail_to(registration.user).exists()


def test_money_that_had_moved_for_a_cancelled_registration(client, registration, paypal, treasurer):
    come_back(client, registration)
    EventRegistration.objects.filter(pk=registration.pk).update(status="cancelled")
    paypal.order = "COMPLETED"

    expire_pending_bank_transfers()

    late = LatePayment.objects.get()
    assert (late.reason, late.payment_id) == ("no_place", "CAP-1")
    assert mail_to(treasurer).count() == 1


def test_money_that_had_moved_for_a_deleted_registration(client, registration, paypal, treasurer):
    come_back(client, registration)
    registration.delete()
    paypal.order = "COMPLETED"

    expire_pending_bank_transfers()

    late = LatePayment.objects.get()
    assert (late.reason, late.event_title, late.amount) == ("unknown", "Winter ride", 50)


# ---------------------------------------------------------------------------
# Staff
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, message, left",
    [
        ("COMPLETED", "the payment has arrived", 0),
        ("APPROVED", "PayPal took no money", 0),
        (None, "no clear answer", 1),
    ],
)
def test_staff_ask_again(client, registration, paypal, treasurer, answer, message, left):
    come_back(client, registration)
    client.force_login(treasurer)
    url = reverse("events_late_payments")
    late = LatePayment.objects.get()
    page = client.get(url).text
    assert "ORDER-1" in page
    assert 'value="ask"' in page
    assert 'value="refunded"' not in page
    paypal.capture = paypal.order = answer

    page = client.post(url, {"payment": late.pk, "decision": "ask"}, follow=True).text

    assert message in page
    assert LatePayment.objects.waiting().count() == left
    assert state(registration)[1] == ("paid" if answer == "COMPLETED" else "pending")


def test_staff_close_what_they_checked_themselves(client, registration, paypal, treasurer):
    come_back(client, registration)
    client.force_login(treasurer)

    client.post(
        reverse("events_late_payments"),
        {"payment": LatePayment.objects.get().pk, "decision": "kept"},
    )

    assert not LatePayment.objects.waiting().exists()
    registration.refresh_from_db()
    assert not registration.payment_in_doubt


def test_only_a_payment_in_doubt_can_be_asked(client, registration, paypal, treasurer):
    late = LatePayment.objects.create(provider="paypal", session_id="ORDER-9", reason="no_place")
    client.force_login(treasurer)

    client.post(reverse("events_late_payments"), {"payment": late.pk, "decision": "ask"})

    assert paypal.asked == []
    assert LatePayment.objects.waiting().get() == late
