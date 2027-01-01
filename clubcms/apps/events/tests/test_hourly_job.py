"""
The hourly job does its own work first.

Questions to a provider can be slow, and the worker stops a task after a minute. So each one
is a task of its own, and a provider that is down stops nothing else.
"""

from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
import stripe
from django.conf import settings
from django.utils import timezone
from django_q.models import OrmQ

from apps.events import tasks
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import capture_paypal_order, close_stripe_checkout, configure_stripe
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db

HOUR = timedelta(hours=1)


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture()
def treasurer():
    return ClubUserFactory(is_superuser=True)


def in_doubt(order_id, **fields):
    registration = EventRegistrationFactory(
        event=EventPageFactory(base_fee=50),
        payment_provider="paypal",
        payment_session_id=order_id,
        payment_amount=50,
        payment_expires_at=timezone.now() + 24 * HOUR,
    )
    return LatePayment.objects.create(
        provider="paypal",
        session_id=order_id,
        registration=registration,
        reason="unverified",
        amount=50,
        **fields,
    )


def told(user):
    return NotificationQueue.objects.filter(recipient=user, title__startswith="Payment to check")


def test_the_job_asks_nobody_itself(paypal, treasurer):
    overdue = EventRegistrationFactory(
        event=EventPageFactory(base_fee=50),
        payment_amount=50,
        payment_expires_at=timezone.now() - HOUR,
    )
    first, second = in_doubt("ORDER-1"), in_doubt("ORDER-2")
    OrmQ.objects.all().delete()

    assert tasks.expire_pending_bank_transfers() == 1

    overdue.refresh_from_db()
    assert overdue.payment_status == "expired"
    assert paypal.asked == []
    asked = [(job.task["func"], job.task["args"]) for job in OrmQ.objects.order_by("pk")]
    assert asked == [
        ("apps.events.tasks.ask_about_paypal_order", (late.pk,)) for late in (first, second)
    ]


def test_a_question_that_fails_does_not_stop_the_others(hourly_job, paypal, caplog):
    first, second = in_doubt("ORDER-1"), in_doubt("ORDER-2")
    paypal.capture = "COMPLETED"
    ask = tasks.ask_paypal_again

    def fail_once(late):
        if late.pk == first.pk:
            raise RuntimeError("PayPal is on fire")
        return ask(late)

    with patch("apps.events.tasks.ask_paypal_again", side_effect=fail_once):
        hourly_job()

    # The task ends well, or the worker would repeat it every two minutes.
    assert "Failed to ask PayPal" in caplog.text
    assert LatePayment.objects.get() == first
    second.registration.refresh_from_db()
    assert second.registration.payment_status == "paid"


def test_nobody_asks_about_what_is_already_answered(paypal):
    late = in_doubt("ORDER-1", decision="not_arrived")

    tasks.ask_about_paypal_order(late.pk)
    tasks.ask_about_paypal_order(late.pk + 1)

    assert paypal.asked == []


def test_a_silent_paypal_fits_in_the_time_of_a_task(shop, monkeypatch):
    """The worker kills a task that takes longer, and then nothing is written down."""
    seconds = []

    def silent(request):
        timeout = request.extensions["timeout"]
        seconds.append(timeout["connect"] + timeout["read"])
        if "oauth2" in request.url.path:
            return httpx.Response(200, json={"access_token": "T"})
        raise httpx.ReadTimeout("nothing", request=request)

    client_class = httpx.Client
    monkeypatch.setattr(
        "apps.events.payment.httpx.Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(silent), **kwargs),
    )

    with pytest.raises(httpx.ReadTimeout):
        capture_paypal_order("ORDER-1", shop)

    assert len(seconds) == 3
    assert sum(seconds) < settings.Q_CLUSTER["timeout"]


def test_staff_hear_about_a_doubt_that_lasts(treasurer, paypal):
    """Not before PayPal was asked again, but also if the questions never run."""
    late = in_doubt("ORDER-1")
    tasks.expire_pending_bank_transfers()
    assert not told(treasurer).exists()

    LatePayment.objects.filter(pk=late.pk).update(received_at=timezone.now() - HOUR)
    tasks.expire_pending_bank_transfers()
    tasks.expire_pending_bank_transfers()

    assert told(treasurer).count() == 1


# ---------------------------------------------------------------------------
# Stripe: the webhook can be missing, or not arrive
# ---------------------------------------------------------------------------


def by_card(deadline_in=24 * HOUR, **fields):
    values = {
        "payment_provider": "stripe",
        "payment_session_id": "cs_1",
        "payment_amount": 50,
        "payment_expires_at": timezone.now() + deadline_in,
        **fields,
    }
    return EventRegistrationFactory(event=EventPageFactory(base_fee=50), **values)


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def overdue_notices(user):
    return NotificationQueue.objects.filter(recipient=user, title__startswith="Overdue")


@pytest.mark.parametrize("deadline_in", [24 * HOUR, -HOUR], ids=["in time", "after the deadline"])
@pytest.mark.parametrize(
    "fields",
    [{}, {"payment_provider": "bank_transfer", "payment_reference": "EVT-1-1-R"}],
    ids=["card", "then a transfer"],
)
def test_the_job_finds_a_payment_that_nobody_reported(
    hourly_job, stripe_session, treasurer, deadline_in, fields
):
    registration = by_card(deadline_in, **fields)
    stripe_session.payment_status, stripe_session.status = "paid", "complete"

    hourly_job()

    registration = stored(registration)
    assert (registration.payment_status, registration.payment_provider) == ("paid", "stripe")
    assert (registration.payment_id, registration.paid_amount) == ("pi_1", 50)
    assert not overdue_notices(treasurer).exists()


def test_stripe_is_asked_before_a_registration_is_overdue(hourly_job, stripe_session, treasurer):
    registration = by_card(-HOUR)

    assert tasks.expire_pending_bank_transfers() == 0
    assert stored(registration).payment_status == "pending"

    hourly_job()
    assert stored(registration).payment_status == "expired"
    assert overdue_notices(treasurer).count() == 1

    hourly_job()
    assert overdue_notices(treasurer).count() == 1


def test_who_has_time_left_is_not_overdue(hourly_job, stripe_session, treasurer):
    registration = by_card()

    hourly_job()

    assert stored(registration).payment_status == "pending"
    assert stored(registration).payment_session_id == "cs_1"


def test_a_page_of_stripe_that_is_over_is_forgotten(hourly_job, stripe_session):
    """So nobody asks about it every hour until the event."""
    registration = by_card()
    stripe_session.status = "expired"

    hourly_job()
    hourly_job()

    assert stored(registration).payment_session_id == ""
    assert stripe_session.retrieve.call_count == 1


def test_a_page_that_this_account_does_not_know_is_forgotten(hourly_job, stripe_session, caplog):
    """For example one of the test mode, when the club goes live."""
    registration = by_card()
    stripe_session.retrieve.side_effect = stripe.InvalidRequestError(
        "No such checkout.session", "id", code="resource_missing"
    )

    hourly_job()

    assert stored(registration).payment_session_id == ""
    assert "ERROR" not in [record.levelname for record in caplog.records]


@pytest.mark.parametrize(
    "answer", [{"side_effect": stripe.APIConnectionError("down")}, {"return_value": None}]
)
def test_without_an_answer_the_registration_waits_one_day(
    hourly_job, stripe_session, treasurer, answer
):
    registration = by_card(-HOUR)
    stripe_session.retrieve.configure_mock(**answer)

    hourly_job()
    assert stored(registration).payment_status == "pending"

    EventRegistration.objects.update(payment_expires_at=timezone.now() - 25 * HOUR)
    hourly_job()
    assert stored(registration).payment_status == "expired"
    assert overdue_notices(treasurer).count() == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_status": "paid"},
        {"status": "cancelled"},
        {"status": "waitlist"},
        {"payment_provider": "paypal", "payment_session_id": "ORDER-1"},
        {"payment_provider": "bank_transfer", "payment_session_id": "ORDER-1"},
        {"payment_session_id": ""},
    ],
    ids=["paid", "cancelled", "waiting", "paypal", "paypal then a transfer", "no page"],
)
def test_nobody_asks_stripe_without_a_reason(hourly_job, stripe_session, fields):
    by_card(**fields)

    hourly_job()

    stripe_session.retrieve.assert_not_called()


def test_nobody_asks_stripe_about_an_event_of_long_ago(hourly_job, stripe_session):
    registration = by_card()
    type(registration.event).objects.update(
        start_date=timezone.now() - 60 * 24 * HOUR, end_date=timezone.now() - 59 * 24 * HOUR
    )

    hourly_job()

    stripe_session.retrieve.assert_not_called()


def test_a_silent_stripe_fits_in_the_time_of_a_task(monkeypatch):
    monkeypatch.setattr(stripe, "default_http_client", None)
    monkeypatch.setattr(stripe, "max_network_retries", 2)

    configure_stripe("sk_test_1")

    seconds = sum(stripe.default_http_client._timeout) * (1 + stripe.max_network_retries)
    assert seconds < settings.Q_CLUSTER["timeout"]


def test_who_pays_and_then_cancels_is_not_lost(payment_settings, stripe_session):
    """The page cannot be closed any more, because the money has arrived."""
    registration = by_card(status="cancelled")
    stripe_session.payment_status, stripe_session.status = "paid", "complete"
    error = stripe.InvalidRequestError("This session is complete", "id")

    with patch("stripe.checkout.Session.expire", side_effect=error):
        close_stripe_checkout("cs_1")

    late = LatePayment.objects.get()
    assert (late.registration, late.reason, late.payment_id) == (registration, "no_place", "pi_1")
