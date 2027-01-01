"""
Staff change the state of a payment, and the money stays where it is.

Any order of changes: test_ledger_sequences.py. The fixtures are in test_ledger.py.
"""

# ruff: noqa: F811

from datetime import date

import pytest
from django.forms.models import model_to_dict
from django.urls import reverse

from apps.events.models import LatePayment, MoneyMovement
from apps.events.payment import decide, payment_details, record_payment
from apps.events.tests.test_ledger import (
    DECEMBER,
    JANUARY,
    book,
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
from apps.events.transfers import mark_payment_received
from apps.factories import ClubUserFactory
from apps.members.deletion import delete

pytestmark = pytest.mark.django_db


@pytest.fixture()
def says(client, treasurer):
    """Save the form with these changes and read the messages above the next page."""

    def save(registration, **changes):
        client.force_login(treasurer)
        values = model_to_dict(stored(registration))
        values = {name: "" if value is None else value for name, value in values.items()}
        url = reverse("eventregistrations:edit", args=[registration.pk])
        page = client.post(url, {**values, **changes}, follow=True)
        return " ".join(str(message) for message in page.context["messages"])

    return save


# ---------------------------------------------------------------------------
# Money of a provider
# ---------------------------------------------------------------------------


def test_a_card_payment_set_to_pending_and_back_is_one_payment(edit, event, clock):
    registration = to_pay(event)
    pay(registration)
    clock(2027, 1, 9, 12)
    edit(registration, payment_status="pending")
    assert stored(registration).received_amount == 50

    after = edit(registration, payment_status="paid")
    pay(registration)  # the job that closes the page finds out that it is paid

    assert book() == [("received", 50)]
    assert not LatePayment.objects.exists()
    assert (after.payment_provider, after.payment_id, after.paid_amount) == ("stripe", "pi_1", 50)
    assert after.paid_on == date(2026, 12, 10)


def test_the_rest_in_cash_is_only_the_rest(edit, event):
    """The way that the form tells staff: a higher price, then pending, then paid."""
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_amount=80)
    edit(registration, payment_status="pending")

    after = edit(registration, payment_status="paid")

    assert book() == [("received", 50), ("received", 30)]
    assert MoneyMovement.objects.latest("pk").provider == ""
    assert (after.received_amount, after.payment_id) == (80, "pi_1")

    edit(registration, payment_status="refunded")
    assert sorted(book()[2:]) == [("refunded", -50), ("refunded", -30)]
    assert stored(registration).received_amount == 0


@pytest.mark.parametrize("where", ["form", "list"])
def test_a_part_by_card_and_the_rest_in_cash(edit, event, where):
    registration = to_pay(event)
    pay(registration, amount=20)
    if where == "form":
        edit(registration, payment_status="paid")
    else:
        edit(registration, payment_status="expired")
        assert mark_payment_received(registration.pk)

    assert book() == [("received", 20), ("received", 30)]
    assert ("Amount paid", "50.00 €") in payment_details(stored(registration))


def test_a_card_payment_does_not_become_a_transfer(edit, event):
    registration = to_pay(event)
    pay(registration)

    after = edit(registration, payment_provider="bank_transfer", payment_id="other")

    assert (after.payment_provider, after.payment_id) == ("stripe", "pi_1")
    assert book() == [("received", 50)]


def test_cash_that_never_came_and_then_a_card(edit, event):
    """The payment in the list is the only one, so nobody is asked to give it back."""
    registration = to_pay(event)
    edit(registration, payment_status="paid")
    pay(registration)
    assert LatePayment.objects.waiting().count() == 1

    edit(registration, payment_status="pending")
    after = edit(registration, payment_status="paid")

    assert not LatePayment.objects.waiting().exists()
    assert (after.payment_id, after.received_amount) == ("pi_1", 50)


def test_an_old_message_does_not_pay_again_after_the_refund(edit, event):
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="refunded")
    edit(registration, payment_status="pending")

    pay(registration)

    assert stored(registration).payment_status == "pending"
    assert book() == [("received", 50), ("refunded", -50)]


# ---------------------------------------------------------------------------
# The months that the accountant has already
# ---------------------------------------------------------------------------


def test_for_free_and_back_leaves_december_alone(edit, event, clock):
    registration = to_pay(event)
    edit(registration, payment_status="paid")
    clock(2027, 1, 9, 12)

    edit(registration, payment_provider="free")
    edit(registration, payment_provider="bank_transfer")

    assert (total(DECEMBER), total(JANUARY)) == (50, 0)


def test_the_same_day_written_again_leaves_december_alone(edit, event, clock):
    registration = to_pay(event)
    edit(registration, payment_status="paid")
    clock(2027, 1, 9, 12)
    edit(registration, payment_status="pending")

    edit(registration, payment_status="paid", paid_on="2026-12-10")

    assert (total(DECEMBER), total(JANUARY)) == (50, 0)


# ---------------------------------------------------------------------------
# No correction gets lost
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("when", ["with the refund", "after it"])
def test_a_day_corrected_on_a_refunded_payment(edit, event, clock, when):
    registration = to_pay(event)
    edit(registration, payment_status="paid")
    clock(2027, 1, 9, 12)
    if when == "after it":
        edit(registration, payment_status="refunded")
        edit(registration, paid_on="2026-11-30")
    else:
        edit(registration, payment_status="refunded", paid_on="2026-11-30")

    november = (date(2026, 11, 1), date(2026, 11, 30))
    assert (total(november), total(DECEMBER), total(JANUARY)) == (50, 0, -50)


def test_the_way_of_paying_corrected_after_the_refund(edit, event, clock):
    registration = to_pay(event)
    edit(registration, payment_status="paid")
    clock(2027, 1, 9, 12)
    edit(registration, payment_status="refunded")

    edit(registration, payment_provider="bank_transfer", payment_reference="EVT-7")

    assert (total(DECEMBER), total(JANUARY)) == (50, -50)
    sums = {}
    for row in MoneyMovement.objects.all():
        key = (row.transfer_reference, row.moved_at.month)
        sums[key] = sums.get(key, 0) + row.amount
    assert sums == {("", 12): 0, ("EVT-7", 12): 50, ("", 1): 0, ("EVT-7", 1): -50}


def test_refunded_by_mistake_and_then_paid(edit, event):
    registration = to_pay(event)
    edit(registration, payment_status="refunded")
    assert book() == []

    after = edit(registration, payment_status="paid")

    assert book() == [("received", 50)]
    assert ("Amount paid", "50.00 €") in payment_details(after)


# ---------------------------------------------------------------------------
# The name follows the registration
# ---------------------------------------------------------------------------


def test_the_payment_of_somebody_else_has_their_name(edit, event, clock, treasurer):
    ada = ClubUserFactory(first_name="Ada", last_name="Rossi", display_name="")
    bruno = ClubUserFactory(first_name="Bruno", last_name="Neri", display_name="")
    registration = to_pay(event, user=ada)
    pay(registration)

    edit(registration, user=bruno.pk)
    assert MoneyMovement.objects.get().person == "Bruno Neri"

    delete(ada.pk, by=treasurer)
    assert MoneyMovement.objects.get().person == "Bruno Neri"
    clock(2027, 3, 1)  # after the event
    delete(bruno.pk, by=treasurer)
    assert (MoneyMovement.objects.get().person, total(DECEMBER)) == ("", 50)


# ---------------------------------------------------------------------------
# What staff read
# ---------------------------------------------------------------------------


def test_the_form_says_that_a_wrong_amount_is_still_there(says, edit, event):
    registration = to_pay(event, payment_amount=500)
    edit(registration, payment_status="paid")

    said = says(registration, payment_amount=50)
    assert "The price is 50.00 €, but the site has 500.00 € written down as received" in said

    edit(registration, payment_status="pending")
    edit(registration, payment_status="paid")
    assert ("Amount paid", "50.00 €") in payment_details(stored(registration))


@pytest.mark.parametrize(
    "changes, text",
    [
        ({"payment_status": "pending"}, "still has 50.00 € written down"),
        ({"payment_provider": "free"}, "keeps its provider and its ID"),
        ({"payment_provider": ""}, "keeps its provider and its ID"),
        ({"payment_id": "other"}, "keeps its provider and its ID"),
        ({"payment_amount": 80}, "If the rest has arrived too"),
        ({"payment_amount": 80, "payment_provider": "bank_transfer"}, "The price is 80.00 €"),
    ],
)
def test_the_form_says_that_card_money_stays(says, event, changes, text):
    registration = to_pay(event)
    pay(registration)

    assert text in says(registration, **changes)
    assert book() == [("received", 50)]


def test_the_form_says_that_nothing_went_back(says, event):
    registration = to_pay(event)

    assert "written down no refund" in says(registration, payment_status="refunded")


@pytest.mark.parametrize("changes", [{"payment_status": "paid"}, {"guest_names": "Anna"}])
def test_the_form_says_nothing_if_all_is_well(says, event, changes):
    said = says(to_pay(event), **changes)

    assert "€" not in said
    assert "provider" not in said


def test_the_form_says_when_it_writes_only_the_rest(says, event):
    registration = to_pay(event)
    pay(registration, amount=20)

    assert "only the rest: 30.00 €" in says(registration, payment_status="paid")


def test_the_form_says_that_a_place_for_free_has_no_money(says, event):
    registration = to_pay(event, payment_provider="free")

    assert "The place is for free" in says(registration, payment_status="paid")
    assert says(registration, notes="Comes by train").count("free") == 0
