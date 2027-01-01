"""
What staff put right in the book of the money, whose name is in it, and how it began.

See also test_ledger.py, which has the fixtures.
"""

# ruff: noqa: F811

from datetime import UTC, date, datetime, timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.db import IntegrityError, transaction
from django.utils import timezone
from wagtail.models import Page, Site

from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import record_payment, settle_paypal_order
from apps.events.retention import clean_past_registrations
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
from apps.factories import ClubUserFactory, EventPageFactory

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Staff correct a payment
# ---------------------------------------------------------------------------


def test_a_payment_that_never_arrived_is_taken_back_today(edit, event, clock):
    """The accountant has the file of December already: that one stays true."""
    registration = to_pay(event, payment_provider="bank_transfer", payment_status="expired")
    assert mark_payment_received(registration.pk)
    clock(2027, 1, 9, 12)

    edit(registration, payment_status="pending")

    assert book(DECEMBER) == [("received", 50)]
    assert book(JANUARY) == [("correction", -50)]
    assert stored(registration).received_amount == 0

    edit(registration, payment_status="paid")
    assert total(JANUARY) == 0
    assert stored(registration).received_amount == 50


def test_only_a_refund_takes_back_the_money_of_a_provider(edit, event):
    """Staff set a real payment to pending, and the hourly job asks the provider again."""
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="pending")
    assert total(DECEMBER) == 50

    for _message in range(2):
        pay(registration)

    assert stored(registration).payment_status == "paid"
    assert book() == [("received", 50)]


@pytest.fixture()
def order(edit, event, shop, paypal):
    """An order of PayPal that is paid, and that staff set to pending."""
    registration = to_pay(event, payment_provider="paypal", payment_session_id="ORDER-1")
    paypal.capture = "COMPLETED"
    assert settle_paypal_order(registration, shop) == "paid"
    edit(registration, payment_status="pending")
    paypal.asked.clear()
    return registration


def test_the_hourly_job_finds_the_money_of_paypal_again(order, paypal, hourly_job):
    """As for Stripe. It only looks: the money has moved already."""
    paypal.order = "COMPLETED"

    hourly_job()
    hourly_job()

    assert stored(order).payment_status == "paid"
    assert book() == [("received", 50)]
    assert paypal.asked == ["order"]


@pytest.mark.parametrize("answer", ["REFUNDED", "PARTIALLY_REFUNDED", 500, None])
def test_what_paypal_has_given_back_is_not_paid(order, paypal, hourly_job, answer):
    """Or PayPal does not say. Staff have no question: the book has the money already."""
    paypal.order = answer

    hourly_job()

    assert stored(order).payment_status == "pending"
    assert not LatePayment.objects.exists()
    assert "order" in paypal.asked


def test_a_test_order_does_not_come_back_when_the_club_is_live(order, shop, paypal, hourly_job):
    """The other account of PayPal does not know it, and now the person pays for real."""
    assert MoneyMovement.objects.get().is_test
    shop.payment_mode, shop.paypal_live_enabled = "live", True
    shop.save()
    paypal.order = "COMPLETED"

    hourly_job()

    assert stored(order).payment_status == "pending"
    assert paypal.asked == []


def test_paypal_is_not_asked_about_what_waits_for_the_staff(event, shop, paypal, hourly_job):
    """An order that nobody has paid yet, and one that was less than the price."""
    to_pay(event, payment_provider="paypal", payment_session_id="ORDER-1")
    little = to_pay(event, payment_provider="paypal", payment_session_id="ORDER-2")
    paypal.capture, paypal.amount = "COMPLETED", "20.00"
    settle_paypal_order(little, shop)
    assert LatePayment.objects.get().reason == "too_little"
    paypal.asked.clear()

    hourly_job()

    assert paypal.asked == []


def test_the_part_that_was_too_little_is_enough_when_staff_add_the_rest(edit, event):
    """The price goes up, and the hourly job finds the card payment again."""
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="pending", payment_amount=80)
    pay(registration)
    assert LatePayment.objects.waiting().get().reason == "too_little"

    edit(registration, payment_status="paid")

    assert LatePayment.objects.get().decision == "kept"
    assert book() == [("received", 50), ("received", 30)]
    assert stored(registration).own_amount == 80


def test_a_refund_that_did_not_happen(edit, event):
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="refunded")

    paid = edit(registration, payment_status="paid")

    assert book() == [("received", 50), ("refunded", -50), ("correction", 50)]
    assert (paid.received_amount, paid.refunded_on) == (50, None)


def test_the_day_of_the_bank_moves_the_money_to_its_month(edit, event, clock):
    clock(2027, 1, 3, 12)
    registration = to_pay(event, payment_provider="bank_transfer", payment_status="expired")
    assert mark_payment_received(registration.pk)

    edit(registration, paid_on="2026-12-30")

    assert (total(DECEMBER), total(JANUARY)) == (50, 0)
    assert book() == [("received", 50), ("correction", -50), ("correction", 50)]
    written = {timezone.localdate(row.written_at) for row in MoneyMovement.objects.all()}
    assert written == {date(2027, 1, 3)}


def test_the_day_of_a_refund_can_be_corrected_too(edit, event, clock):
    registration = to_pay(event)
    pay(registration)
    clock(2027, 1, 3, 12)
    edit(registration, payment_status="refunded")

    edit(registration, refunded_on="2026-12-30")

    assert (total(DECEMBER), total(JANUARY)) == (0, 0)


def test_cash_that_was_a_transfer(edit, event):
    registration = to_pay(event, payment_status="paid")

    edit(registration, payment_provider="bank_transfer", payment_reference="EVT-7")

    found = [(r.provider, r.transfer_reference, int(r.amount)) for r in MoneyMovement.objects.all()]
    assert found == [("", "", 50), ("", "", -50), ("bank_transfer", "EVT-7", 50)]
    assert stored(registration).received_amount == 50


@pytest.mark.parametrize("where", ["form", "list"])
def test_a_transfer_has_nothing_of_the_card_before(edit, event, where):
    registration = to_pay(event, payment_reference="EVT-9")
    pay(registration, amount=70)
    edit(registration, payment_status="refunded")
    edit(registration, payment_status="expired", payment_provider="bank_transfer")
    assert book() == [("received", 70), ("refunded", -70)]

    if where == "form":
        edit(registration, payment_status="paid")
    else:
        assert mark_payment_received(registration.pk)

    last = MoneyMovement.objects.latest("pk")
    assert (last.kind, last.provider, int(last.amount)) == ("received", "bank_transfer", 50)
    assert (last.payment_id, last.transfer_reference) == ("", "EVT-9")
    after = stored(registration)
    assert (after.received_amount, after.paid_amount, after.payment_id) == (50, None, "")


def test_a_place_that_staff_give_for_free_is_no_money(edit, event):
    """Also if the price stays where it was, and if they think about it later."""
    at_once, later = to_pay(event), to_pay(event)
    edit(at_once, payment_status="paid", payment_provider="free")
    assert book() == []

    edit(later, payment_status="paid")
    edit(later, payment_provider="free")
    assert book() == [("received", 50), ("correction", -50)]
    assert stored(later).received_amount == 0

    edit(later, payment_provider="bank_transfer")
    assert stored(later).received_amount == 50


def test_an_id_that_was_missing_needs_no_correction(edit, event):
    registration = to_pay(event, payment_status="paid", payment_provider="bank_transfer")

    edit(registration, payment_id="CRO-1")

    [row] = MoneyMovement.objects.all()
    assert (row.amount, row.payment_id) == (50, "CRO-1")


@pytest.mark.parametrize("changes", [{}, {"guest_names": "Anna"}, {"status": "cancelled"}])
def test_other_changes_write_nothing(edit, event, changes):
    registration = to_pay(event)
    pay(registration)

    edit(registration, **changes)

    assert book() == [("received", 50)]


def test_after_a_refund_the_old_order_pays_nothing(edit, event):
    """Stripe says for ever that the old page is paid."""
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="refunded")

    again = edit(registration, payment_status="pending")

    assert (again.stripe_page, again.payment_id, again.paid_amount) == ("", "", None)
    assert total(DECEMBER) == 0


def test_the_database_refuses_the_same_payment_twice():
    values = {"kind": "received", "amount": 50, "provider": "stripe", "session_id": "cs_1"}
    MoneyMovement.objects.create(moved_at=timezone.now(), **values)

    with pytest.raises(IntegrityError), transaction.atomic():
        MoneyMovement.objects.create(moved_at=timezone.now(), **values)


def test_the_money_and_the_status_change_together(event, monkeypatch):
    registration = to_pay(event)
    monkeypatch.setattr(
        "apps.events.payment._mark_as_paid", lambda *args, **kwargs: 1 / 0
    )

    with pytest.raises(ZeroDivisionError):
        pay(registration)

    assert book() == []
    assert stored(registration).payment_status == "pending"


# ---------------------------------------------------------------------------
# Whose money it was
# ---------------------------------------------------------------------------


def test_the_name_is_the_one_of_the_list(event):
    ada = ClubUserFactory(first_name="Ada", last_name="Rossi", display_name="Falcon")
    pay(to_pay(event, user=ada), 1)
    pay(to_pay(event, user=None, first_name="Bo", last_name="Li", email="bo@example.org"), 2)
    pay(None, 3)

    names = list(MoneyMovement.objects.order_by("pk").values_list("person", flat=True))
    assert names == ["Ada Rossi (Falcon)", "Bo Li", ""]


def test_a_guest_is_forgotten_a_year_after_the_event(event, clock):
    registration = to_pay(event, user=None, first_name="Bo", email="bo@example.org")
    pay(registration)
    clock(2028, 3, 1, 12)

    clean_past_registrations()

    row = MoneyMovement.objects.get()
    assert (row.person, row.amount, row.registration) == ("", 50, registration)


# ---------------------------------------------------------------------------
# The migration
# ---------------------------------------------------------------------------


def fill():
    """What the migration does, from an empty book."""
    MoneyMovement.objects.all().delete()
    module = import_module("apps.events.migrations.0015_book_of_the_money")
    module.fill(apps, None)


def rows():
    return [
        (row.kind, int(row.amount), timezone.localdate(row.moved_at).day, row.day_is_known)
        for row in MoneyMovement.objects.order_by("pk")
    ]


def test_the_migration_writes_what_the_site_knows(event, shop):
    ada = ClubUserFactory(first_name="Ada", last_name="Rossi", display_name="Falcon")
    known = {"payment_status": "paid", "paid_on": date(2026, 12, 8)}
    by_card = {"payment_provider": "stripe", "payment_id": "pi_9", "payment_session_id": "cs_9"}
    to_pay(event, user=ada, paid_amount=45, payment_reference="EVT-1", **known, **by_card)
    to_pay(event, payment_status="paid")
    to_pay(event, **{**known, "payment_status": "refunded", "refunded_on": date(2026, 12, 9)})
    to_pay(event, payment_amount=20, payment_status="paid", payment_provider="free")
    to_pay(event)

    fill()

    assert rows() == [
        ("received", 45, 8, True),
        ("received", 50, 10, False),
        ("received", 50, 8, True),
        ("refunded", -50, 9, True),
    ]
    card = MoneyMovement.objects.order_by("pk").first()
    assert (card.person, card.site, card.event_title) == (
        "Ada Rossi (Falcon)", shop.site, "Winter ride"
    )
    assert (card.session_id, card.payment_id, card.transfer_reference) == ("cs_9", "pi_9", "")
    assert card.event_day == date(2027, 2, 1)


def test_the_migration_and_the_site_write_the_same_late_payments(event, clock):
    """Each of them once, also the ones that staff have accepted or given back."""
    from apps.events.cancellations import cancel_registration
    from apps.events.payment import decide

    little, twice, gone = to_pay(event), to_pay(event), to_pay(event, status="cancelled")
    pay(little, 1, amount=20)
    decide(LatePayment.objects.get(session_id="cs_1").pk, "kept")
    pay(twice, 2)
    pay(twice, 3)
    decide(LatePayment.objects.get(session_id="cs_3").pk, "refunded")
    pay(gone, 4)
    pay(None, 5)
    cancel_registration(twice.pk, by_the_person=True)
    decide(LatePayment.objects.get(session_id="cs_2").pk, "refunded")
    names = ["kind", "amount", "provider", "session_id", "payment_id", "event_title", "person"]
    written = set(MoneyMovement.objects.values_list(*names))

    fill()

    assert set(MoneyMovement.objects.values_list(*names)) == written
    assert MoneyMovement.objects.count() == len(written) == 7


def test_money_in_doubt_is_not_in_the_book(event):
    LatePayment.objects.create(
        provider="paypal", session_id="O-1", amount=50, reason="unverified",
        registration=to_pay(event),
    )

    fill()

    assert rows() == []


def test_the_migration_finds_the_site_of_each_event(event, shop):
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=Page(title="Second club", slug="second-club"))
    second = Site.objects.create(hostname="second.example", port=80, root_page=home)
    there = EventPageFactory(title="Other ride", parent=home)
    of_main, of_second = (to_pay(ride, payment_status="paid") for ride in (event, there))

    fill()

    assert MoneyMovement.objects.get(registration=of_main).site == shop.site
    assert MoneyMovement.objects.get(registration=of_second).site == second
