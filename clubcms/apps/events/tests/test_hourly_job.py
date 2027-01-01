"""
The hourly job does its own work first.

Questions to a provider can be slow, and the worker stops a task after a minute. So each one
is a task of its own, and a provider that is down stops nothing else.
"""

from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from django.conf import settings
from django.utils import timezone
from django_q.models import OrmQ

from apps.events import tasks
from apps.events.models import LatePayment
from apps.events.payment import capture_paypal_order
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
