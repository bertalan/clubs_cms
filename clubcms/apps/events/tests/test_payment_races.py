"""
Two answers about the same money: a provider and the staff, two of the staff, two open pages.

One payment is written down once, and no money is lost because somebody was faster.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Permission
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.events.models import EventRegistration, EventRegistrationQuerySet, LatePayment
from apps.events.payment import (
    answer_doubt,
    ask_paypal_again,
    open_checkout,
    record_payment,
    settle_paypal_order,
)
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db

PENDING = "PayPal calls this payment pending"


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
        "payment_provider": "paypal",
        "payment_session_id": "ORDER-1",
        "payment_amount": 50,
        "payment_expires_at": timezone.now() + timedelta(days=5),
        **fields,
    }
    registration = EventRegistrationFactory(
        event=EventPageFactory(title="Winter ride", base_fee=50), **values
    )
    NotificationQueue.objects.all().delete()
    return registration


@pytest.fixture()
def registration():
    return to_pay()


@pytest.fixture()
def doubt(registration, paypal, shop):
    """PayPal did not answer when the person came back."""
    settle_paypal_order(registration, shop)
    return LatePayment.objects.get()


@pytest.fixture()
def post(client, treasurer, django_capture_on_commit_callbacks):
    """What staff press on the page of the payments to check, and what they read then."""

    def send(late, decision):
        client.force_login(treasurer)
        with django_capture_on_commit_callbacks(execute=True):
            return client.post(
                reverse("events_late_payments"),
                {"payment": late.pk, "decision": decision},
                follow=True,
            ).text

    return send


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def mail_to(user):
    return NotificationQueue.objects.filter(recipient=user)


# ---------------------------------------------------------------------------
# Staff answer while the site waits for PayPal
# ---------------------------------------------------------------------------


def test_paypal_completes_the_payment_that_staff_saw(registration, doubt, paypal):
    paypal.capture, paypal.amount = "COMPLETED", "49.00"
    paypal.meanwhile = lambda: answer_doubt(doubt.pk, arrived=True)

    assert ask_paypal_again(doubt) == "paid"

    registration = stored(registration)
    assert (registration.payment_status, registration.payment_id) == ("paid", "CAP-1")
    assert registration.paid_amount == 49
    assert not LatePayment.objects.exists()


def test_the_payment_to_refund_gets_its_id_too(registration, doubt, paypal, post):
    """Or the refund would not close the registration."""
    EventRegistration.objects.update(status="cancelled")
    paypal.order = "COMPLETED"
    paypal.meanwhile = lambda: answer_doubt(doubt.pk, arrived=True)

    ask_paypal_again(doubt)

    late = LatePayment.objects.get()
    assert (late.reason, late.payment_id) == ("no_place", "CAP-1")
    post(late, "refunded")
    assert stored(registration).payment_status == "refunded"


def test_money_that_arrives_after_another_payment_is_a_second_one(registration, doubt):
    """The order is still in the registration, but somebody paid it by bank transfer."""
    EventRegistration.objects.update(payment_status="paid", payment_provider="bank_transfer")

    answer_doubt(doubt.pk, arrived=True)

    assert LatePayment.objects.get().reason == "paid"


@pytest.mark.parametrize("arrived", [True, False])
def test_nobody_hears_a_no_that_comes_too_late(registration, doubt, paypal, arrived):
    paypal.capture, paypal.order = 422, "APPROVED"
    paypal.meanwhile = lambda: answer_doubt(doubt.pk, arrived=arrived)

    assert ask_paypal_again(doubt) == "closed"

    # One message at most, the one that follows the answer of the staff.
    told = mail_to(registration.user).filter(title__startswith="Payment not received")
    assert told.count() == (0 if arrived else 1)


def test_nobody_hears_a_no_after_paying_in_another_way(registration, doubt, paypal):
    paypal.capture, paypal.order = 422, "APPROVED"
    paypal.meanwhile = lambda: EventRegistration.objects.update(
        payment_status="paid", payment_provider="bank_transfer"
    )

    assert ask_paypal_again(doubt) == "unpaid"

    assert not LatePayment.objects.exists()
    assert not mail_to(registration.user).exists()


# ---------------------------------------------------------------------------
# Two of the staff
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("second", ["arrived", "not_arrived"])
def test_only_the_first_answer_counts(registration, doubt, post, second):
    first = {"arrived": False, "not_arrived": True}[second]
    lock = EventRegistrationQuerySet.select_for_update
    waiting = [first]

    def somebody_is_faster(queryset, *args, **kwargs):
        if waiting:
            assert answer_doubt(doubt.pk, arrived=waiting.pop())
        return lock(queryset, *args, **kwargs)

    with patch.object(EventRegistrationQuerySet, "select_for_update", somebody_is_faster):
        page = post(doubt, second)

    assert "somebody else has already decided" in page
    assert "Your decision is saved" not in page
    assert stored(registration).payment_status == ("paid" if first else "pending")


# ---------------------------------------------------------------------------
# PayPal calls the payment pending
# ---------------------------------------------------------------------------


@pytest.fixture()
def pending(registration, paypal, shop):
    paypal.capture = paypal.order = "PENDING"
    settle_paypal_order(registration, shop)
    return LatePayment.objects.get()


def test_staff_read_that_it_is_pending(pending, client, treasurer):
    client.force_login(treasurer)

    page = client.get(reverse("events_late_payments")).text

    assert PENDING in page
    assert "CAP-1" in page


def test_a_doubt_becomes_pending(doubt, paypal, client, treasurer):
    client.force_login(treasurer)
    assert PENDING not in client.get(reverse("events_late_payments")).text
    paypal.capture, paypal.amount = "PENDING", "49.00"

    assert ask_paypal_again(doubt) == "unknown"

    assert PENDING in client.get(reverse("events_late_payments")).text
    assert LatePayment.objects.get().amount == 49


def test_a_pending_payment_that_staff_gave_up_can_still_end(
    registration, pending, paypal, post, hourly_job, django_capture_on_commit_callbacks
):
    post(pending, "not_arrived")
    [message] = mail_to(registration.user)
    assert "you have paid nothing" not in message.body
    assert "You can choose again how to pay." in message.body
    paypal.asked.clear()

    hourly_job()
    LatePayment.objects.update(decided_at=timezone.now() - timedelta(days=40))
    hourly_job()
    assert paypal.asked == ["order", "order"]  # the site only looks
    assert stored(registration).payment_status == "pending"

    paypal.order = "COMPLETED"
    with django_capture_on_commit_callbacks(execute=True):
        hourly_job()
    assert stored(registration).payment_status == "paid"
    assert stored(registration).payment_id == "CAP-1"
    assert not LatePayment.objects.exists()


def test_the_late_end_is_a_second_payment(registration, pending, paypal, post, hourly_job):
    post(pending, "not_arrived")
    EventRegistration.objects.update(
        payment_status="paid", payment_provider="stripe", payment_session_id="cs_1"
    )
    paypal.order = "COMPLETED"

    hourly_job()

    late = LatePayment.objects.waiting().get()
    assert (late.reason, late.payment_id, late.registration) == ("paid", "CAP-1", registration)


@pytest.mark.parametrize("end", ["DECLINED", "FAILED", "REFUNDED"])
def test_a_no_ends_the_questions_without_a_second_message(
    registration, pending, paypal, post, hourly_job, end
):
    post(pending, "not_arrived")
    paypal.order = end
    paypal.asked.clear()

    hourly_job()
    hourly_job()

    assert paypal.asked == ["order"]
    assert mail_to(registration.user).count() == 1


def test_a_silent_paypal_is_asked_for_a_week_more(registration, doubt, paypal, post, hourly_job):
    """Staff found nothing, and the site had never seen a capture."""
    post(doubt, "not_arrived")
    paypal.asked.clear()

    hourly_job()
    assert paypal.asked == ["order"]

    LatePayment.objects.update(decided_at=timezone.now() - timedelta(days=8))
    hourly_job()
    assert paypal.asked == ["order"]


def test_the_site_takes_no_money_after_the_answer_of_the_staff(
    registration, doubt, paypal, post, hourly_job
):
    """Also if the registration gets the order back, for example in the admin."""
    post(doubt, "not_arrived")
    EventRegistration.objects.update(payment_session_id="ORDER-1")
    paypal.capture, paypal.order = "COMPLETED", "APPROVED"
    paypal.asked.clear()

    hourly_job()

    assert paypal.asked == ["order"]


# ---------------------------------------------------------------------------
# Two open pages
# ---------------------------------------------------------------------------


@pytest.fixture()
def first_page(shop, stripe_session, worker):
    """The person has a page of Stripe open and opens another payment."""
    registration = to_pay(payment_provider="stripe", payment_session_id="cs_old")

    def another(provider):
        stripe_session.id = "cs_new"
        request = RequestFactory().get("/", HTTP_HOST="localhost")
        assert open_checkout(provider, registration, shop, request)
        return registration

    return another


@pytest.mark.parametrize("provider, session", [("stripe", "cs_new"), ("paypal", "ORDER-1")])
def test_a_new_payment_closes_the_page_before(first_page, paypal, worker, provider, session):
    with patch("stripe.checkout.Session.expire") as expire:
        registration = first_page(provider)
        assert stored(registration).payment_session_id == session
        worker()

    expire.assert_called_once_with("cs_old")


@pytest.mark.parametrize("provider", ["stripe", "paypal"])
def test_the_page_before_was_already_paid(
    first_page, stripe_session, paypal, worker, provider
):
    """Without the webhook nobody else would find it."""
    registration = first_page(provider)
    paid = SimpleNamespace(
        id="cs_old",
        payment_status="paid",
        payment_intent="pi_old",
        amount_total=5000,
        metadata=SimpleNamespace(
            registration_id=str(registration.pk), event_id=str(registration.event_id)
        ),
    )
    stripe_session.retrieve.side_effect = lambda session_id: paid

    def expire(session_id):
        if session_id == "cs_old":
            raise stripe.InvalidRequestError("This session is complete", "id")

    with patch("stripe.checkout.Session.expire", side_effect=expire) as closed:
        worker()
        worker()

    registration = stored(registration)
    assert (registration.payment_status, registration.payment_id) == ("paid", "pi_old")
    assert not LatePayment.objects.exists()
    # And nobody can pay a second time on the new page.
    pages = ["cs_old", "cs_new"] if provider == "stripe" else ["cs_old"]
    assert [call.args[0] for call in closed.call_args_list] == pages


def test_money_from_paypal_closes_the_page_of_stripe(worker):
    registration = to_pay(payment_provider="stripe", payment_session_id="cs_1")

    record_payment("paypal", "ORDER-1", "CAP-1", registration_pk=registration.pk, amount=50)

    with patch("stripe.checkout.Session.expire") as expire:
        worker()
    expire.assert_called_once_with("cs_1")


def test_the_first_payment_closes_nothing(shop, stripe_session, worker):
    registration = to_pay(payment_provider="", payment_session_id="")
    request = RequestFactory().get("/", HTTP_HOST="localhost")

    open_checkout("stripe", registration, shop, request)
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=50)

    with patch("stripe.checkout.Session.expire") as expire:
        worker()
    expire.assert_not_called()


# ---------------------------------------------------------------------------
# After a refund
# ---------------------------------------------------------------------------


def test_who_gets_back_less_than_the_price_can_pay_again(
    client, post, stripe_session, hourly_job
):
    registration = to_pay(payment_provider="stripe", payment_session_id="cs_1")
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=20)
    hourly_job()
    stripe_session.retrieve.assert_not_called()  # staff already have it

    post(LatePayment.objects.get(), "refunded")
    hourly_job()

    stripe_session.retrieve.assert_not_called()
    assert stored(registration).payment_session_id == ""
    message = mail_to(registration.user).get()
    assert "You can choose again how to pay." in message.body
    assert message.url == events_area_url("payment_choice", args=[registration.pk])
    client.force_login(registration.user)
    assert 'value="stripe"' in client.get(message.url).text

    # Stripe sends the webhook again: staff have already decided.
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=20)
    assert not LatePayment.objects.waiting().exists()


def test_the_refund_leaves_a_newer_payment_alone(post):
    """Who paid in another way in the meantime hears nothing."""
    registration = to_pay(payment_provider="stripe", payment_session_id="cs_1")
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=20)
    EventRegistration.objects.update(
        payment_status="paid", payment_provider="bank_transfer", payment_session_id="cs_2"
    )

    post(LatePayment.objects.get(), "refunded")

    assert stored(registration).payment_status == "paid"
    assert stored(registration).payment_session_id == "cs_2"
    assert not mail_to(registration.user).exists()
