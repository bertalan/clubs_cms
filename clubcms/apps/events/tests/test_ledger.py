"""
The book of the money: one row for each movement, and the past never changes.

The file for the accountant and the confirmation read only this.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.urls import reverse

from apps.events.accounts import movements_between
from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import (
    answer_doubt,
    check_stripe_session,
    decide,
    payment_details,
    record_payment,
)
from apps.events.transfers import mark_payment_received
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.members.deletion import delete

pytestmark = pytest.mark.django_db

DECEMBER = (date(2026, 12, 1), date(2026, 12, 31))
JANUARY = (date(2027, 1, 1), date(2027, 1, 31))


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    def move(*moment):
        now = datetime(*moment, tzinfo=UTC)
        monkeypatch.setattr("django.utils.timezone.now", lambda: now)

    move(2026, 12, 10, 12)
    return move


@pytest.fixture()
def event():
    return EventPageFactory(
        title="Winter ride", base_fee=50, start_date=datetime(2027, 2, 1, 9, tzinfo=UTC)
    )


@pytest.fixture()
def treasurer(client):
    user = ClubUserFactory(username="treasurer", is_staff=True)
    names = ["access_admin", "change_eventregistration", "add_eventregistration"]
    user.user_permissions.add(*Permission.objects.filter(codename__in=names))
    return user


@pytest.fixture()
def edit(client, treasurer):
    """Save the form of the registration with these changes, like staff."""

    def save(registration, **changes):
        client.force_login(treasurer)  # the clock moves, and the session would be over
        registration = stored(registration)
        values = model_to_dict(registration)
        values = {name: "" if value is None else value for name, value in values.items()}
        response = client.post(
            reverse("eventregistrations:edit", args=[registration.pk]), {**values, **changes}
        )
        assert response.status_code == 302, response.context["form"].errors
        return stored(registration)

    return save


def to_pay(event, **fields):
    return EventRegistrationFactory(event=event, **{"payment_amount": 50, **fields})


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def pay(registration, number=1, amount=50, provider="stripe"):
    record_payment(
        provider,
        f"cs_{number}",
        f"pi_{number}",
        registration_pk=registration and registration.pk,
        amount=amount,
        event_title="Winter ride",
    )


def book(period=None):
    """Kind and amount of each movement, as they were written."""
    rows = MoneyMovement.objects.order_by("pk")
    if period:
        rows = sorted(movements_between(*period), key=lambda row: row.pk)
    return [(row.kind, int(row.amount)) for row in rows]


def total(period):
    return sum(row.amount for row in movements_between(*period))


# ---------------------------------------------------------------------------
# The past stays as it was
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who_goes", ["registration", "member", "event"])
def test_the_money_of_december_stays(
    event, clock, who_goes, treasurer, django_capture_on_commit_callbacks
):
    registration = to_pay(event, user=ClubUserFactory(first_name="Ada", last_name="Rossi"))
    pay(registration)
    clock(2027, 3, 9, 12)

    with django_capture_on_commit_callbacks(execute=True):
        if who_goes == "registration":
            stored(registration).delete()
        elif who_goes == "member":
            delete(registration.user.pk, by=treasurer)
        else:
            event.delete()

    [row] = movements_between(*DECEMBER)
    assert (row.amount, row.event_title, row.event_day) == (50, "Winter ride", date(2027, 2, 1))
    assert row.person == ""


def test_a_new_price_is_no_money(edit, event, clock):
    registration = to_pay(event, payment_provider="bank_transfer", payment_reference="EVT-1")
    assert mark_payment_received(registration.pk)
    clock(2027, 1, 9, 12)

    registration = edit(registration, payment_amount=150)

    assert book(DECEMBER) == [("received", 50)]
    assert book(JANUARY) == []
    assert ("Amount paid", "50.00 €") in payment_details(registration)


def test_who_pays_again_in_another_way_has_two_payments(edit, event, clock):
    registration = to_pay(event, payment_reference="EVT-1")
    pay(registration)
    edit(registration, payment_status="refunded")
    clock(2027, 1, 9, 12)
    edit(registration, payment_status="pending", payment_amount=60)
    edit(registration, payment_provider="bank_transfer")

    assert mark_payment_received(registration.pk)

    assert book(DECEMBER) == [("received", 50), ("refunded", -50)]
    [row] = movements_between(*JANUARY)
    assert (row.amount, row.provider, row.payment_id) == (60, "bank_transfer", "")
    assert row.transfer_reference == "EVT-1"
    assert stored(registration).payment_id == ""
    assert ("Amount paid", "60.00 €") in payment_details(stored(registration))


def test_the_form_can_go_from_refunded_to_a_new_payment(edit, event, clock):
    registration = to_pay(event, payment_reference="EVT-1")
    pay(registration)
    edit(registration, payment_status="refunded")
    clock(2027, 1, 9, 12)

    new = edit(
        registration, payment_status="paid", payment_provider="bank_transfer", payment_amount=60
    )

    assert book(DECEMBER) == [("received", 50), ("refunded", -50)]
    [row] = movements_between(*JANUARY)
    assert (row.amount, row.payment_id, row.transfer_reference) == (60, "", "EVT-1")
    assert (new.paid_on, new.refunded_on, new.paid_amount) == (date(2027, 1, 9), None, None)
    assert ("Amount paid", "60.00 €") in payment_details(new)


def test_a_free_registration_that_gets_a_price(edit, event, client):
    registration = to_pay(
        event, payment_amount=0, payment_status="paid", payment_provider="free"
    )

    raised = edit(registration, payment_amount=20)
    assert book() == []
    assert payment_details(raised) == []

    edit(raised, payment_status="pending")
    paid = edit(raised, payment_status="paid")
    assert book() == [("received", 20)]
    assert paid.payment_provider == ""
    assert ("Amount paid", "20.00 €") in payment_details(paid)


def test_staff_read_that_a_higher_price_is_no_money(client, treasurer, event):
    registration = to_pay(event)
    pay(registration)
    client.force_login(treasurer)
    values = model_to_dict(stored(registration))
    values = {name: "" if value is None else value for name, value in values.items()}

    page = client.post(
        reverse("eventregistrations:edit", args=[registration.pk]),
        {**values, "payment_amount": 150},
        follow=True,
    ).text

    assert "the site has 50.00 € written down as received" in page


def test_two_files_add_up(event, clock):
    for number in (1, 2):
        pay(to_pay(event), number)
    clock(2027, 1, 9, 12)
    registration = EventRegistration.objects.first()
    cancel_registration(registration.pk, by_the_person=True)
    assert decide(LatePayment.objects.get().pk, "refunded")

    assert (total(DECEMBER), total(JANUARY)) == (100, -50)


# ---------------------------------------------------------------------------
# Each way to pay writes one row
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["waiting", "cancelled", "gone", "too_little"])
def test_the_same_message_twice_is_one_row(event, state):
    registration = None if state == "gone" else to_pay(event)
    if state == "cancelled":
        cancel_registration(registration.pk)
    amount = 20 if state == "too_little" else 50

    for _message in range(3):
        pay(registration, amount=amount)

    assert book() == [("received", amount)]


def test_the_webhook_and_who_comes_back_are_one_row(event, stripe_session):
    registration = to_pay(event, payment_provider="stripe", payment_session_id="cs_1")
    stripe_session.payment_status = "paid"

    assert check_stripe_session(registration) == "paid"
    pay(registration)
    assert check_stripe_session(stored(registration)) == "paid"

    assert book() == [("received", 50)]


@pytest.mark.parametrize("decision, left", [("kept", 20), ("refunded", 0)])
def test_staff_decide_about_money_that_is_there_already(event, decision, left):
    pay(to_pay(event), amount=20)
    late = LatePayment.objects.get()

    assert decide(late.pk, decision)
    assert not decide(late.pk, decision)

    assert book()[0] == ("received", 20)
    assert total(DECEMBER) == left


@pytest.mark.parametrize("status", ["registered", "cancelled"])
def test_a_second_payment_is_money_too(event, status):
    registration = to_pay(event, status=status)
    pay(registration, 1)
    pay(registration, 2)

    for late in LatePayment.objects.all():
        assert decide(late.pk, "refunded")

    assert total(DECEMBER) == (50 if status == "registered" else 0)
    assert len(book()) == (3 if status == "registered" else 4)


@pytest.mark.parametrize("provider", ["", "bank_transfer"])
@pytest.mark.parametrize("deleted", [False, True])
def test_the_club_gives_back_what_staff_received(
    event, provider, deleted, django_capture_on_commit_callbacks
):
    registration = to_pay(
        event,
        payment_provider=provider,
        payment_reference="EVT-1" if provider else "",
        payment_status="expired",
    )
    assert mark_payment_received(registration.pk)
    assert not mark_payment_received(registration.pk)
    with django_capture_on_commit_callbacks(execute=True):
        if deleted:
            stored(registration).delete()
        else:
            cancel_registration(registration.pk, by_the_person=True)

    assert decide(LatePayment.objects.get().pk, "refunded")

    assert book() == [("received", 50), ("refunded", -50)]


def test_a_refund_in_the_form_and_in_the_list_is_one(edit, event):
    registration = to_pay(event)
    pay(registration)
    cancel_registration(registration.pk, by_the_person=True)

    edit(registration, payment_status="refunded")
    decide(LatePayment.objects.get().pk, "refunded")

    assert book() == [("received", 50), ("refunded", -50)]


def test_staff_say_that_the_order_has_arrived_before_paypal_does(event):
    registration = to_pay(event, payment_provider="paypal", payment_session_id="cs_1")
    doubt = LatePayment.objects.create(
        provider="paypal",
        session_id="cs_1",
        registration=registration,
        reason="unverified",
        amount=50,
    )
    assert book() == []

    assert answer_doubt(doubt.pk, arrived=True)
    pay(registration, provider="paypal", amount=Decimal("49"))

    assert book() == [("received", 50), ("correction", -1)]
    assert set(MoneyMovement.objects.values_list("payment_id", flat=True)) == {"pi_1"}
    assert stored(registration).received_amount == 49


def test_staff_add_a_registration_that_is_paid(client, treasurer, event):
    client.force_login(treasurer)
    response = client.post(
        reverse("eventregistrations:add"),
        {
            "event": event.pk,
            "email": "guest@example.org",
            "status": "registered",
            "guests": 0,
            "payment_status": "paid",
            "payment_amount": 50,
        },
    )

    assert response.status_code == 302, response.context["form"].errors
    assert book() == [("received", 50)]
