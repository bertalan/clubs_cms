"""
PayPal does not say if the money has moved.

Nobody pays twice, staff find the order, and the site asks again.
"""

from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.db.models import F
from django.urls import reverse

from apps.events.models import EventRegistration, LatePayment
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


def test_the_list_does_not_ask_to_pay_while_it_is_in_doubt(client, registration, paypal):
    """The button said "Pay", and the page behind it "do not pay again"."""
    address = events_area_url("payment_choice", args=[registration.pk])

    def button():
        page = BeautifulSoup(client.get(events_area_url("my_registrations")).content, "html.parser")
        return page.main.select_one(f'td a[href="{address}"]').find(string=True, recursive=False)

    client.force_login(registration.user)
    assert button() == "Pay"

    come_back(client, registration)
    assert button() == "View details"


@pytest.mark.parametrize("answer", ["CREATED", "APPROVED"])
def test_a_clear_no_lets_the_person_try_again(client, registration, paypal, answer):
    """PayPal refuses the capture, and the order has none."""
    paypal.capture, paypal.order = 422, answer

    response = come_back(client, registration)

    assert response.url == events_area_url("payment_cancel", args=[registration.pk])
    assert not LatePayment.objects.exists()


@pytest.mark.parametrize("answer", [None, 401, 409, 429, 500, 503])
def test_an_order_without_a_capture_is_not_a_no(client, registration, paypal, answer, hourly_job):
    """The capture can still end: only PayPal refusing it is a clear answer."""
    paypal.capture, paypal.order = answer, "APPROVED"

    response = come_back(client, registration)

    assert response.url == events_area_url("payment_success", args=[registration.pk])
    registration.refresh_from_db()
    assert registration.payment_question

    # It ended, and the job finds it.
    paypal.order = "COMPLETED"
    hourly_job()
    assert state(registration) == ("registered", "paid", "CAP-1")


@pytest.mark.parametrize("order, paid", [("COMPLETED", True), ("APPROVED", False)])
def test_a_refusal_because_the_money_was_already_taken(client, registration, paypal, order, paid):
    paypal.capture, paypal.issue, paypal.order = 422, "ORDER_ALREADY_CAPTURED", order

    come_back(client, registration)

    registration.refresh_from_db()
    assert (registration.payment_status == "paid") is paid
    assert (registration.payment_question is None) is paid


@pytest.mark.parametrize("seen_in", ["capture", "order"])
@pytest.mark.parametrize(
    "status, payment_status, doubts",
    [
        ("COMPLETED", "paid", 0),
        ("PENDING", "pending", 1),
        ("PARTIALLY_REFUNDED", "pending", 1),
        ("SOMETHING_NEW", "pending", 1),
        ("DECLINED", "pending", 0),
        ("FAILED", "pending", 0),
        ("REFUNDED", "pending", 0),
    ],
)
def test_the_status_of_the_capture_decides(
    client, registration, paypal, seen_in, status, payment_status, doubts
):
    """The order is COMPLETED in all these cases."""
    setattr(paypal, seen_in, status)

    come_back(client, registration)

    assert state(registration)[1] == payment_status
    assert LatePayment.objects.waiting().count() == doubts


def test_a_completed_order_without_its_capture_is_not_clear(client, registration, monkeypatch):
    def answer(request):
        return httpx.Response(200, json={"access_token": "T", "status": "COMPLETED"})

    client_class = httpx.Client
    monkeypatch.setattr(
        "apps.events.payment.httpx.Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(answer)),
    )

    come_back(client, registration)

    assert state(registration)[1] == "pending"
    assert LatePayment.objects.get().reason == "unverified"


def test_the_same_capture_has_always_the_same_number(client, registration, paypal, hourly_job):
    """So PayPal knows that it is one request, and takes the money once."""
    come_back(client, registration)
    come_back(client, registration)
    hourly_job()

    assert paypal.asked.count("capture") == 3
    [request_id] = paypal.request_ids
    assert "ORDER-1" in request_id


def test_the_log_has_nothing_about_the_payer(client, registration, paypal, caplog):
    paypal.order = "APPROVED"

    come_back(client, registration)

    assert "ORDER-1" in caplog.text
    assert "payer@example.org" not in caplog.text


@pytest.mark.parametrize(
    "answer, expected", [("COMPLETED", ("paid", 0)), (422, ("pending", 0)), (None, ("pending", 1))]
)
def test_the_page_can_be_opened_again(client, registration, paypal, answer, expected):
    come_back(client, registration)
    paypal.capture, paypal.order = answer, "APPROVED"

    come_back(client, registration)

    assert (state(registration)[1], LatePayment.objects.count()) == expected


# ---------------------------------------------------------------------------
# The hourly job
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("capture", ["COMPLETED", None])
def test_the_job_takes_what_the_person_approved(
    client, registration, paypal, treasurer, capture, hourly_job, django_capture_on_commit_callbacks
):
    """Also if PayPal had already moved the money: then only the order says it."""
    come_back(client, registration)
    paypal.capture, paypal.order = capture, "COMPLETED"

    with django_capture_on_commit_callbacks(execute=True):
        hourly_job()

    assert state(registration) == ("registered", "paid", "CAP-1")
    assert not LatePayment.objects.exists()
    assert mail_to(registration.user).get().notification_type == "payment_confirmed"
    assert not mail_to(treasurer).exists()


def test_the_job_tells_the_person_that_nothing_was_paid(
    client, registration, paypal, treasurer, hourly_job
):
    come_back(client, registration)
    paypal.capture, paypal.order = 422, "APPROVED"

    hourly_job()

    assert state(registration)[1] == "pending"
    assert not LatePayment.objects.exists()
    notice = mail_to(registration.user).get()
    assert notice.title == "Payment not received: Winter ride"
    assert notice.url == events_area_url("payment_choice", args=[registration.pk])
    assert not mail_to(treasurer).exists()
    assert 'value="paypal"' in client.get(notice.url).text


def test_who_got_the_money_back_hears_nothing_from_the_job(
    client, registration, paypal, hourly_job
):
    """Staff refunded it at PayPal, which tells the person."""
    come_back(client, registration)
    paypal.order = "REFUNDED"

    hourly_job()

    assert state(registration)[1] == "pending"
    assert not LatePayment.objects.exists()
    assert not mail_to(registration.user).exists()


def test_staff_hear_once_when_paypal_stays_silent(
    client, registration, paypal, treasurer, hourly_job
):
    come_back(client, registration)

    for _hour in range(3):
        hourly_job()
        received = F("received_at") - timedelta(hours=1)
        LatePayment.objects.update(received_at=received)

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
def test_the_site_moves_no_money_that_nobody_waits_for(
    client, registration, paypal, change, hourly_job
):
    come_back(client, registration)
    EventRegistration.objects.filter(pk=registration.pk).update(**change)
    paypal.asked.clear()
    paypal.capture, paypal.order = "COMPLETED", "APPROVED"

    hourly_job()

    assert paypal.asked == ["order"]
    # The first capture can still end.
    assert LatePayment.objects.get().reason == "unverified"
    assert not mail_to(registration.user).exists()


def test_money_that_had_moved_for_a_cancelled_registration(
    client, registration, paypal, treasurer, hourly_job
):
    come_back(client, registration)
    EventRegistration.objects.filter(pk=registration.pk).update(status="cancelled")
    paypal.order = "COMPLETED"

    hourly_job()

    late = LatePayment.objects.get()
    assert (late.reason, late.payment_id) == ("no_place", "CAP-1")
    assert mail_to(treasurer).count() == 1


def test_money_that_had_moved_for_a_deleted_registration(
    client, registration, paypal, treasurer, hourly_job
):
    come_back(client, registration)
    registration.delete()
    paypal.order = "COMPLETED"

    hourly_job()

    late = LatePayment.objects.get()
    assert (late.reason, late.event_title, late.amount) == ("unknown", "Winter ride", 50)


# ---------------------------------------------------------------------------
# Staff
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, message, left",
    [
        ("COMPLETED", "the payment has arrived", 0),
        (422, "PayPal took no money", 0),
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
    paypal.capture, paypal.order = answer, "APPROVED"

    page = client.post(url, {"payment": late.pk, "decision": "ask"}, follow=True).text

    assert message in page
    assert LatePayment.objects.waiting().count() == left
    assert state(registration)[1] == ("paid" if answer == "COMPLETED" else "pending")


@pytest.fixture()
def answer(client, registration, paypal, treasurer, django_capture_on_commit_callbacks):
    """Staff looked on the site of PayPal and say what they found."""
    come_back(client, registration)
    late = LatePayment.objects.get()

    def post(decision):
        client.force_login(treasurer)
        url = reverse("events_late_payments")
        with django_capture_on_commit_callbacks(execute=True):
            client.post(url, {"payment": late.pk, "decision": decision})
        return client.get(url).text

    return post


def test_staff_say_that_it_has_arrived(answer, registration):
    assert "ORDER-1" not in answer("arrived")

    assert state(registration)[:2] == ("registered", "paid")
    assert not LatePayment.objects.exists()
    assert mail_to(registration.user).get().notification_type == "payment_confirmed"


def test_it_has_arrived_but_the_place_is_gone(answer, registration, treasurer):
    EventRegistration.objects.filter(pk=registration.pk).update(status="cancelled")

    # The same payment asks the next question: does the club give it back?
    assert 'value="refunded"' in answer("arrived")

    assert state(registration)[:2] == ("cancelled", "paid")
    assert LatePayment.objects.get().reason == "no_place"
    assert not mail_to(registration.user).exists()


def test_staff_say_that_it_has_not_arrived(client, answer, registration, paypal):
    answer("not_arrived")
    answer("arrived")  # another tab, or a double click

    assert state(registration)[:2] == ("registered", "pending")
    assert LatePayment.objects.get().decision == "not_arrived"
    notice = mail_to(registration.user).get()
    assert notice.title == "Payment not received: Winter ride"

    # The person chooses again, and the page of the earlier order takes no money.
    client.force_login(registration.user)
    assert 'value="paypal"' in client.get(notice.url).text
    paypal.asked.clear()
    paypal.capture = "COMPLETED"
    come_back(client, registration)
    assert paypal.asked == []


def test_it_has_not_arrived_and_the_person_had_paid_in_another_way(answer, registration):
    rows = EventRegistration.objects.filter(pk=registration.pk)
    rows.update(payment_status="paid", payment_provider="bank_transfer")

    answer("not_arrived")

    assert state(registration)[1] == "paid"
    assert not LatePayment.objects.waiting().exists()
    assert not mail_to(registration.user).exists()


@pytest.mark.parametrize("decision", ["kept", "refunded"])
def test_a_doubt_is_not_a_refund(answer, registration, decision):
    answer(decision)
    assert LatePayment.objects.waiting().get().reason == "unverified"


@pytest.mark.parametrize("decision", ["arrived", "not_arrived"])
def test_only_a_doubt_has_these_answers(client, treasurer, decision):
    late = LatePayment.objects.create(provider="stripe", session_id="cs_9", reason="no_place")
    client.force_login(treasurer)

    client.post(reverse("events_late_payments"), {"payment": late.pk, "decision": decision})

    assert LatePayment.objects.waiting().get() == late


def test_only_a_payment_in_doubt_can_be_asked(client, registration, paypal, treasurer):
    late = LatePayment.objects.create(provider="paypal", session_id="ORDER-9", reason="no_place")
    client.force_login(treasurer)

    client.post(reverse("events_late_payments"), {"payment": late.pk, "decision": "ask"})

    assert paypal.asked == []
    assert LatePayment.objects.waiting().get() == late
