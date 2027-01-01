"""
Money that arrives when no registration waits for it: cancelled, deleted, paid twice.

It is written down, it never brings a registration back, and staff decide.
"""

import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
import stripe
from django.contrib.auth.models import Permission
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import (
    capture_paypal_order,
    create_stripe_checkout_session,
    record_payment,
)
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.transfers import cancel_overdue_registration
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
def event():
    return EventPageFactory(title="Winter ride", max_attendees=2, base_fee=50)


def unpaid(event, session="cs_1", **fields):
    values = {
        "payment_provider": "stripe",
        "payment_session_id": session,
        "payment_amount": 50,
        **fields,
    }
    registration = EventRegistrationFactory(event=event, **values)
    NotificationQueue.objects.all().delete()
    return registration


def stripe_says_paid(client, registration, session="cs_1", payment="pi_1", **metadata):
    """The webhook of a session that was opened for this registration."""
    metadata = metadata or {
        "registration_id": str(registration.pk),
        "event_id": str(registration.event_id),
        "event": "Winter ride",
    }
    event = stripe.StripeObject.construct_from(
        {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": session,
                    "payment_intent": payment,
                    "amount_total": 5000,
                    "metadata": metadata,
                }
            },
        },
        "sk_test_xxx",
    )
    with patch("apps.events.views.stripe_lib.Webhook.construct_event", return_value=event):
        response = client.post(
            reverse("events:stripe_webhook"), json.dumps({}), content_type="application/json"
        )
    assert response.status_code == 200


def state(registration):
    registration = EventRegistration.objects.get(pk=registration.pk)
    return registration.status, registration.payment_status, registration.payment_id


def tasks(user):
    return NotificationQueue.objects.filter(recipient=user, notification_type="staff_task")


# ---------------------------------------------------------------------------
# Stripe
# ---------------------------------------------------------------------------


def test_money_for_a_registration_that_staff_cancelled(client, event, treasurer):
    registration = unpaid(event, payment_status="expired", guests=1)
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    cancel_overdue_registration(registration.pk)

    # Stripe can send the same event more than once.
    stripe_says_paid(client, registration)
    stripe_says_paid(client, registration)

    assert state(registration) == ("cancelled", "paid", "pi_1")
    assert state(waiting)[0] == "registered"
    late = LatePayment.objects.get()
    assert (late.registration, late.payment_id, late.amount) == (registration, "pi_1", 50)
    assert (late.provider, late.reason, late.event_title) == ("stripe", "no_place", "Winter ride")
    notice = tasks(treasurer).get()
    assert "Winter ride" in notice.title
    assert "pi_1" in notice.body
    assert notice.url == reverse("events_late_payments")


def test_money_for_a_registration_that_was_deleted(client, event, treasurer):
    registration = unpaid(event)
    pk, event_id = registration.pk, registration.event_id
    registration.delete()
    metadata = {"registration_id": str(pk), "event_id": str(event_id), "event": "Winter ride"}

    for _delivery in range(2):
        stripe_says_paid(client, None, **metadata)

    late = LatePayment.objects.get()
    assert late.registration is None
    assert (late.reason, late.event_title, late.amount) == ("unknown", "Winter ride", 50)
    assert tasks(treasurer).count() == 1


def test_money_for_an_event_that_is_no_longer_online(client, event, treasurer):
    registration = unpaid(event)
    event.unpublish()

    stripe_says_paid(client, registration)

    assert state(registration) == ("registered", "paid", "pi_1")
    assert LatePayment.objects.get().reason == "offline"
    assert tasks(treasurer).count() == 1


def test_money_for_an_event_that_was_deleted(client, event, treasurer):
    registration = unpaid(event)
    metadata = {
        "registration_id": str(registration.pk),
        "event_id": str(event.pk),
        "event": "Winter ride",
    }
    event.delete()

    stripe_says_paid(client, None, **metadata)

    assert LatePayment.objects.get().event_title == "Winter ride"
    assert tasks(treasurer).count() == 1


@pytest.mark.parametrize("provider", ["stripe", "paypal", "bank_transfer"])
def test_an_earlier_session_still_pays(client, event, treasurer, provider):
    """The person opened the payment again, or chose another way, and paid in the first tab."""
    registration = unpaid(event, session="other", payment_provider=provider)

    stripe_says_paid(client, registration, session="cs_1")
    stripe_says_paid(client, registration, session="cs_1")

    assert state(registration) == ("registered", "paid", "pi_1")
    registration.refresh_from_db()
    assert (registration.payment_provider, registration.payment_session_id) == ("stripe", "cs_1")
    assert not LatePayment.objects.exists()


def test_a_second_payment_goes_to_staff(client, event, treasurer):
    registration = unpaid(event, session="cs_2")

    stripe_says_paid(client, registration, session="cs_1", payment="pi_1")
    stripe_says_paid(client, registration, session="cs_2", payment="pi_2")
    stripe_says_paid(client, registration, session="cs_1", payment="pi_1")

    assert state(registration) == ("registered", "paid", "pi_1")
    late = LatePayment.objects.get()
    assert (late.reason, late.payment_id) == ("paid", "pi_2")


def test_a_card_payment_after_staff_marked_the_transfer_as_received(client, event, treasurer):
    registration = unpaid(event, payment_status="paid", payment_provider="bank_transfer")

    stripe_says_paid(client, registration)

    assert LatePayment.objects.get().reason == "paid"


def test_a_refund_is_not_undone_by_a_late_delivery(client, event, treasurer):
    registration = unpaid(event, payment_status="refunded", payment_id="pi_1")

    stripe_says_paid(client, registration)

    assert state(registration) == ("registered", "refunded", "pi_1")
    assert not LatePayment.objects.exists()


@pytest.mark.parametrize("metadata", [{"order": "7"}, {"registration_id": "x", "event_id": "1"}])
def test_a_session_of_another_program_is_ignored(client, treasurer, metadata):
    stripe_says_paid(client, None, session="cs_shop", **metadata)

    assert not LatePayment.objects.exists()


def test_the_registration_of_another_event_is_not_touched(client, event, treasurer):
    """The number alone proves nothing: another site can use the same account."""
    registration = unpaid(event)
    metadata = {"registration_id": str(registration.pk), "event_id": "0", "event": "Other"}

    stripe_says_paid(client, None, session="cs_9", **metadata)

    assert state(registration)[:2] == ("registered", "pending")
    late = LatePayment.objects.get()
    assert (late.registration, late.reason) == (None, "unknown")


def test_the_session_remembers_the_event(event, shop):
    registration = unpaid(event, session="")
    request = RequestFactory().get("/", HTTP_HOST="localhost")
    session = MagicMock(id="cs_new", url="https://checkout.stripe.test/cs")

    with patch("stripe.checkout.Session.create", return_value=session) as create:
        create_stripe_checkout_session(registration, shop, request)

    assert create.call_args.kwargs["metadata"]["event"] == "Winter ride"


@patch("stripe.checkout.Session.retrieve")
def test_the_page_after_the_payment_tells_the_truth(retrieve, client, event, treasurer):
    """The person comes back from Stripe before the webhook."""
    registration = unpaid(event, status="cancelled")
    retrieve.return_value = SimpleNamespace(
        id="cs_1", payment_status="paid", payment_intent="pi_1", amount_total=5000
    )
    client.force_login(registration.user)

    page = client.get(events_area_url("payment_success", args=[registration.pk])).text

    assert "You are registered for this event" not in page
    assert "your registration is cancelled" in page
    assert state(registration) == ("cancelled", "paid", "pi_1")
    assert tasks(treasurer).count() == 1


# ---------------------------------------------------------------------------
# PayPal: the money moves only when the site asks for it
# ---------------------------------------------------------------------------


def paypal_return(client, registration):
    client.force_login(registration.user)
    return client.get(reverse("events:paypal_return", args=[registration.pk]))


@pytest.mark.parametrize("change", ["cancel", "delete"])
@patch("apps.events.payment.capture_paypal_order")
def test_a_registration_that_ends_during_the_capture(capture, client, event, treasurer, change):
    registration = unpaid(event, session="ORDER-1", payment_provider="paypal")

    def meanwhile(order_id, payment_settings):
        rows = EventRegistration.objects.filter(pk=registration.pk)
        rows.delete() if change == "delete" else rows.update(status="cancelled")
        return {"status": "COMPLETED", "id": "CAP-1", "amount": Decimal(50)}

    capture.side_effect = meanwhile

    paypal_return(client, registration)

    late = LatePayment.objects.get()
    assert (late.provider, late.session_id, late.payment_id) == ("paypal", "ORDER-1", "CAP-1")
    assert (late.amount, late.event_title) == (50, "Winter ride")
    if change == "cancel":
        assert state(registration) == ("cancelled", "paid", "CAP-1")
    assert tasks(treasurer).count() == 1


@patch("apps.events.payment.capture_paypal_order")
def test_no_money_is_taken_for_an_event_that_is_no_longer_online(capture, client, event):
    registration = unpaid(event, session="ORDER-1", payment_provider="paypal")
    event.unpublish()

    paypal_return(client, registration)

    capture.assert_not_called()


@pytest.mark.parametrize("problem", ["timeout", "already captured"])
@patch("apps.events.payment.get_paypal_access_token", return_value="TOKEN")
def test_a_capture_without_a_clear_answer_asks_for_the_order(token, monkeypatch, shop, problem):
    """The money may have moved: PayPal knows."""

    def answer(request):
        if request.method == "GET":
            assert request.url.path == "/v2/checkout/orders/ORDER-1"
            captures = [{"id": "CAP-1", "status": "COMPLETED", "amount": {"value": "50.00"}}]
            order = {
                "status": "COMPLETED",
                "purchase_units": [{"payments": {"captures": captures}}],
            }
            return httpx.Response(200, json=order)
        if problem == "timeout":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(422, json={"name": "UNPROCESSABLE_ENTITY"})

    client_class = httpx.Client
    monkeypatch.setattr(
        "apps.events.payment.httpx.Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(answer)),
    )

    assert capture_paypal_order("ORDER-1", shop) == {
        "status": "COMPLETED",
        "id": "CAP-1",
        "amount": Decimal(50),
    }


# ---------------------------------------------------------------------------
# Nobody can be told
# ---------------------------------------------------------------------------


def test_the_hourly_job_tells_who_can_decide_later(event, caplog):
    registration = unpaid(event, status="cancelled")
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk)
    assert LatePayment.objects.exists()
    assert not NotificationQueue.objects.exists()
    caplog.clear()

    expire_pending_bank_transfers()

    assert "Nobody can be told" in caplog.text
    treasurer = ClubUserFactory(is_superuser=True)
    expire_pending_bank_transfers()
    expire_pending_bank_transfers()
    assert tasks(treasurer).count() == 1


@patch("apps.notifications.services.create_notification", side_effect=RuntimeError)
def test_a_notice_that_fails_does_not_lose_the_payment(create, client, event, treasurer):
    registration = unpaid(event, status="cancelled")

    stripe_says_paid(client, registration)

    assert LatePayment.objects.count() == 1


# ---------------------------------------------------------------------------
# The decision of staff
# ---------------------------------------------------------------------------


@pytest.fixture()
def late(event):
    registration = unpaid(event, status="cancelled")
    record_payment(
        "stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=Decimal(50)
    )
    return LatePayment.objects.get()


def test_the_page_lists_what_waits(client, late, treasurer):
    client.force_login(treasurer)

    page = client.get(reverse("events_late_payments")).text

    assert "Winter ride" in page
    assert "pi_1" in page
    assert late.registration.user.get_visible_name(viewer=treasurer) in page
    assert reverse("eventregistrations:edit", args=[late.registration_id]) in page


@pytest.mark.parametrize("reason", dict(LatePayment.REASON_CHOICES))
def test_the_help_is_true_for_every_payment(client, late, treasurer, reason):
    """A low payment can be accepted, and nobody refunds one that has perhaps not arrived."""
    LatePayment.objects.update(reason=reason)
    client.force_login(treasurer)
    page = client.get(reverse("events_late_payments")).text

    assert "no registration was waiting" not in page
    assert ("If you refund it" in page) == (reason != "unverified")
    assert ("give the person a place" in page) == (reason in ("no_place", "cancelled"))
    assert ("PayPal has not said if some" in page) == (reason == "unverified")


def test_who_has_a_place_again_needs_no_other(client, late, treasurer):
    EventRegistration.objects.update(status="registered")
    client.force_login(treasurer)

    assert "give the person a place" not in client.get(reverse("events_late_payments")).text


@pytest.mark.parametrize(
    "decision, payment_status", [("refunded", "refunded"), ("kept", "paid")]
)
def test_a_decision_closes_it(client, late, treasurer, decision, payment_status):
    client.force_login(treasurer)
    url = reverse("events_late_payments")

    client.post(url, {"payment": late.pk, "decision": decision})
    # Another tab, or a double click.
    client.post(url, {"payment": late.pk, "decision": "refunded"})

    late.refresh_from_db()
    assert late.decision == decision
    assert late.decided_at <= timezone.now()
    assert state(late.registration) == ("cancelled", payment_status, "pi_1")
    assert "pi_1" not in client.get(url).text


def test_the_refund_of_a_second_payment_leaves_the_first(client, event, treasurer):
    registration = unpaid(event, payment_status="paid", payment_id="pi_1")
    record_payment("stripe", "cs_2", "pi_2", registration_pk=registration.pk)
    client.force_login(treasurer)

    client.post(
        reverse("events_late_payments"),
        {"payment": LatePayment.objects.get().pk, "decision": "refunded"},
    )

    assert state(registration) == ("registered", "paid", "pi_1")


@pytest.mark.parametrize("data", [{}, {"payment": "x", "decision": "refunded"}, {"decision": "kept"}])
def test_a_wrong_answer_changes_nothing(client, late, treasurer, data):
    client.force_login(treasurer)

    response = client.post(reverse("events_late_payments"), data)

    assert response.status_code == 302
    late.refresh_from_db()
    assert late.decision == ""


def test_the_page_needs_the_permission(client, late):
    editor = ClubUserFactory(is_staff=True)
    editor.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(editor)
    url = reverse("events_late_payments")

    assert client.get(url).status_code == 302
    client.post(url, {"payment": late.pk, "decision": "refunded"})

    late.refresh_from_db()
    assert late.decision == ""
    assert url not in client.get(reverse("wagtailadmin_home")).text


def test_the_home_page_of_the_admin_shows_what_waits(client, late, event, treasurer):
    unpaid(event, session="", payment_provider="bank_transfer", payment_status="expired")
    unpaid(event, session="", payment_provider="bank_transfer", payment_status="expired")
    client.force_login(treasurer)
    home = reverse("wagtailadmin_home")

    page = client.get(home).text

    assert "2 registrations were not paid in time and wait for your decision" in page
    assert reverse("eventregistrations:index") + "?overdue=true" in page
    assert "1 payment waits for your decision" in page
    assert reverse("events_late_payments") in page

    LatePayment.objects.all().delete()
    EventRegistration.objects.all().delete()
    page = client.get(home).text
    assert "wait for your decision" not in page
    assert reverse("events_late_payments") not in page
