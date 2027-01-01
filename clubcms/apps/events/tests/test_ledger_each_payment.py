"""
A registration can have more than one payment, and each one goes its own way.

What staff decide, or correct, is about one of them. The fixtures are in test_ledger.py.
"""

# ruff: noqa: F811

from collections import Counter

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import decide, payment_details, record_payment
from apps.events.tests.test_ledger import (
    DECEMBER,
    JANUARY,
    clock,
    edit,
    event,
    pay,
    shop,
    stored,
    to_pay,
    total,
    treasurer,
)
from apps.events.tests.test_ledger_states import says
from apps.events.transfers import mark_payment_received
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventsAreaPageFactory

pytestmark = pytest.mark.django_db


def each():
    """What the club has of each payment, by provider and ID."""
    money = Counter()
    for row in MoneyMovement.objects.all():
        money[row.provider, row.payment_id or row.transfer_reference] += int(row.amount)
    return {payment: amount for payment, amount in money.items() if amount}


def question(**about):
    return LatePayment.objects.waiting().get(**about)


def by_transfer(registration):
    EventRegistration.objects.filter(pk=registration.pk).update(
        payment_provider="bank_transfer", payment_reference="EVT-1"
    )


# ---------------------------------------------------------------------------
# A refund in the list
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["keep the second", "refund the first"])
def test_a_refund_in_the_list_is_about_one_payment(edit, event, first):
    registration = to_pay(event)
    pay(registration)
    pay(registration, number=2)
    cancel_registration(registration.pk, by_the_person=True)
    steps = [("paid", "kept"), ("cancelled", "refunded")]

    for reason, decision in steps if first == "keep the second" else reversed(steps):
        assert decide(question(reason=reason).pk, decision)

    assert each() == {("stripe", "pi_2"): 50}
    after = stored(registration)
    assert (after.payment_status, after.payment_id) == ("paid", "pi_2")

    edit(registration, payment_status="refunded")
    assert each() == {}


@pytest.mark.parametrize("order", [("pi_1", "pi_2"), ("pi_2", "pi_1")])
def test_after_the_last_refund_the_registration_is_refunded(event, order):
    registration = to_pay(event)
    pay(registration)
    pay(registration, number=2)
    cancel_registration(registration.pk, by_the_person=True)

    for number in order:
        assert stored(registration).payment_status == "paid"
        assert decide(question(payment_id=number).pk, "refunded")

    assert each() == {}
    assert stored(registration).payment_status == "refunded"


def test_who_cancels_has_a_question_for_each_payment(edit, event):
    """The rest in cash does not go back through Stripe."""
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="pending", payment_amount=80)
    edit(registration, payment_status="paid")

    cancel_registration(registration.pk, by_the_person=True)

    asked = LatePayment.objects.filter(reason="cancelled").order_by("pk")
    assert [(late.provider, late.payment_id, late.amount) for late in asked] == [
        ("stripe", "pi_1", 50),
        ("", "", 30),
    ]
    assert decide(asked[1].pk, "refunded")
    assert each() == {("stripe", "pi_1"): 50}


@pytest.mark.parametrize("state", ["paid", "refunded", "pending"])
@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"payment_provider": "bank_transfer", "payment_reference": "EVT-1"},
        {"payment_id": "BANK-9"},  # one transfer for two people
    ],
    ids=["cash", "transfer", "same number"],
)
def test_a_deleted_registration_gives_back_only_what_is_left(edit, event, fields, state):
    """Nothing tells any more whose cash it was, and the 50 of somebody else stay."""
    registration = to_pay(event, **fields)
    other = to_pay(event, payment_id=fields.get("payment_id", ""))
    for who in (registration, other):
        edit(who, payment_status="paid")
    cancel_registration(registration.pk, by_the_person=True)
    edit(registration, payment_status=state)

    stored(registration).delete()

    assert decide(question().pk, "refunded")
    assert sum(each().values()) == 50
    assert stored(other).received_amount == 50


# ---------------------------------------------------------------------------
# A transfer after a card payment
# ---------------------------------------------------------------------------


def test_a_transfer_that_staff_received_is_all_there(edit, event, clock):
    registration = to_pay(event)
    pay(registration, provider="paypal")
    edit(registration, payment_status="pending")
    by_transfer(registration)
    clock(2027, 1, 9, 12)

    assert mark_payment_received(registration.pk)

    assert (total(DECEMBER), total(JANUARY)) == (50, 50)
    assert each() == {("paypal", "pi_1"): 50, ("bank_transfer", "EVT-1"): 50}
    after = stored(registration)
    assert (after.payment_provider, after.payment_id) == ("bank_transfer", "")
    assert ("Amount paid", "50.00 €") in payment_details(after)

    # It is more than the price, so staff find the first one in the list.
    assert decide(question(payment_id="pi_1").pk, "refunded")
    assert each() == {("bank_transfer", "EVT-1"): 50}
    assert stored(registration).payment_status == "paid"


@pytest.mark.parametrize("before", ["waiting", "kept"])
def test_a_part_by_card_and_then_the_whole_transfer(edit, event, before):
    registration = to_pay(event)
    pay(registration, amount=20)
    if before == "kept":
        decide(question().pk, "kept")
        edit(registration, payment_status="pending")
    by_transfer(registration)

    assert mark_payment_received(registration.pk)

    assert each() == {("stripe", "pi_1"): 20, ("bank_transfer", "EVT-1"): 50}
    assert question().payment_id == "pi_1"


@pytest.fixture()
def decision(client, treasurer):
    """The page where staff say that a payment has arrived: its buttons, and a click on one."""

    def page(registration, click=None):
        client.force_login(treasurer)
        url = reverse("events_transfer_decision", args=[registration.pk])
        if click:
            return client.post(url, {click["name"]: click["value"]}, follow=True).text
        html = BeautifulSoup(client.get(url).content, "html.parser")
        buttons = html.select("main form button[value]")
        return {" ".join(button.text.split()): button for button in buttons}

    return page


def part_by_card(edit, event, before):
    """50 by card for a price of 80, and the person has chosen a transfer for the rest."""
    registration = to_pay(event, payment_amount=80 if before == "waiting" else 50)
    pay(registration, amount=50)
    if before == "a new price":
        edit(registration, payment_status="pending", payment_amount=80)
    by_transfer(registration)
    return registration


@pytest.mark.parametrize("before", ["waiting", "a new price"])
def test_a_part_by_card_and_then_a_transfer_for_the_rest(edit, event, decision, before):
    registration = part_by_card(edit, event, before)
    buttons = decision(registration)
    assert list(buttons) == [
        "The missing 30.00 € has arrived",
        "The whole price has arrived: 80.00 €",
    ]

    decision(registration, buttons["The missing 30.00 € has arrived"])

    assert each() == {("stripe", "pi_1"): 50, ("bank_transfer", "EVT-1"): 30}
    after = stored(registration)
    assert (after.payment_status, after.payment_provider) == ("paid", "bank_transfer")
    assert ("Amount paid", "80.00 €") in payment_details(after)
    # The card payment counts for the price, so there is nothing to decide about it.
    assert not LatePayment.objects.waiting().exists()
    # Both go back with the registration.
    edit(registration, payment_status="refunded")
    assert each() == {}


def test_the_whole_price_by_transfer_after_a_part_by_card(edit, event, decision):
    registration = part_by_card(edit, event, "waiting")

    decision(registration, decision(registration)["The whole price has arrived: 80.00 €"])

    assert each() == {("stripe", "pi_1"): 50, ("bank_transfer", "EVT-1"): 80}
    assert question().payment_id == "pi_1"


def test_the_missing_part_is_not_the_same_any_more(edit, event, decision):
    """The page was open while somebody else gave the card payment back."""
    registration = part_by_card(edit, event, "waiting")
    button = decision(registration)["The missing 30.00 € has arrived"]
    assert decide(question().pk, "refunded")

    assert "Nothing changed" in decision(registration, button)
    assert "Nothing changed" in decision(registration, {"name": "rest", "value": "30,00"})

    assert each() == {}
    assert stored(registration).payment_status == "pending"


@pytest.mark.parametrize("amount, is_test", [(0, False), (80, False), (50, True)])
def test_without_a_part_there_is_one_button(edit, event, decision, amount, is_test):
    """Test money is no part of the price."""
    registration = to_pay(event, payment_amount=80)
    if amount:
        record_payment(
            "stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=amount,
            is_test=is_test,
        )
        edit(registration, payment_status="pending")
    by_transfer(registration)

    [(text, button)] = decision(registration).items()
    decision(registration, button)

    assert text == "Transfer received"
    assert each()["bank_transfer", "EVT-1"] == 80


# ---------------------------------------------------------------------------
# A corrected day
# ---------------------------------------------------------------------------


def test_a_corrected_day_is_about_the_payment_of_the_registration(edit, event, clock):
    registration = to_pay(event)
    pay(registration)
    clock(2027, 1, 9, 12)
    pay(registration, number=2)
    decide(question().pk, "kept")

    edit(registration, paid_on="2026-12-09")

    assert (total(DECEMBER), total(JANUARY)) == (50, 50)


# ---------------------------------------------------------------------------
# A card refunded, then cash
# ---------------------------------------------------------------------------


def test_the_text_about_cash_after_a_refund_leads_to_cash(says, event):
    registration = to_pay(event)
    pay(registration)

    text = says(registration, payment_provider="")
    assert "choose the new way in Payment provider" in text

    says(registration, payment_status="refunded")
    says(registration, payment_status="paid", payment_provider="")

    assert each() == {("", ""): 50}
    after = stored(registration)
    assert (after.payment_provider, after.payment_id) == ("", "")


# ---------------------------------------------------------------------------
# Whether there is a refund to decide
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["stripe", "paypal"])
@pytest.mark.parametrize("how", ["cancels", "is deleted"])
def test_money_of_a_payment_set_to_pending_is_to_decide(
    edit, event, provider, how, django_capture_on_commit_callbacks
):
    registration = to_pay(event)
    pay(registration, provider=provider)
    edit(registration, payment_status="pending")

    with django_capture_on_commit_callbacks(execute=True):
        if how == "cancels":
            cancel_registration(registration.pk, by_the_person=True)
        else:
            stored(registration).delete()

    late = question(reason="cancelled")
    assert (late.provider, late.payment_id, late.amount) == (provider, "pi_1", 50)
    assert decide(late.pk, "refunded")
    assert each() == {}
    if how == "cancels":
        assert stored(registration).payment_status == "refunded"


def test_who_cancels_reads_that_the_club_decides(client, edit, event):
    EventsAreaPageFactory()
    registration = to_pay(event, user=ClubUserFactory())
    pay(registration)
    edit(registration, payment_status="pending")

    client.force_login(registration.user)
    page = client.post(events_area_url("cancel", args=[registration.pk]), follow=True)

    assert "the club knows it and decides about the refund" in page.text


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_status": "paid", "payment_provider": "free"},
        {"payment_status": "paid", "payment_amount": 0},
        {"payment_status": "pending", "payment_provider": "bank_transfer"},
        {"payment_status": "expired", "payment_session_id": "cs_1"},
    ],
)
def test_without_money_there_is_nothing_to_decide(event, fields):
    registration = to_pay(event, **fields)

    cancel_registration(registration.pk, by_the_person=True)

    assert not LatePayment.objects.exists()
