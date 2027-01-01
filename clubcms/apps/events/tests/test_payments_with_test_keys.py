"""
Payments made with the test keys of Stripe or PayPal: everything goes on as with a real one, and
the site says everywhere that no money has moved. The accounts never see them.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.urls import reverse
from openpyxl import load_workbook
from wagtail.models import ModelLogEntry, Site

from apps.events.accounts import movements_between
from apps.events.cancellations import cancel_registration
from apps.events.guests import guest_url
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import (
    answer_doubt,
    ask_paypal_again,
    decide,
    payment_details,
    record_payment,
    record_stripe_payment,
    settle_paypal_order,
)
from apps.events.transfers import mark_payment_received
from apps.events.utils import events_area_url
from apps.events.views_export import PAYMENTS_ACTION
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue
from apps.website.models import PaymentSettings

pytestmark = pytest.mark.django_db

DECEMBER = (date(2026, 12, 1), date(2026, 12, 31))
JANUARY = (date(2027, 1, 1), date(2027, 1, 31))
FILE = "/admin/eventregistrations/payments/"
LIST = "/admin/eventregistrations/"
NO_MONEY = "No money has moved"


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    """In test mode, with real keys too. ``go_live`` is what the club does when it opens."""
    payment_settings.stripe_live_enabled = payment_settings.paypal_live_enabled = True
    payment_settings.stripe_live_secret_key = "sk_live_xxx"
    payment_settings.stripe_live_webhook_secret = "whsec_live_xxx"
    payment_settings.paypal_live_client_id = "paypal_live_id"
    payment_settings.paypal_live_secret = "paypal_live_secret"
    payment_settings.save()
    return payment_settings


def go_live():
    PaymentSettings.objects.update(payment_mode="live")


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
def panel(client):
    """The admin, for somebody who can change the registrations and make the files."""
    user = ClubUserFactory(username="treasurer", is_staff=True)
    names = [
        "access_admin", "view_eventregistration", "change_eventregistration", "export_payments",
        "export_eventregistration",
    ]
    user.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def open_it():
        client.force_login(user)  # the clock moves, and the session would be over
        return client

    return open_it


@pytest.fixture()
def edit(panel):
    def save(registration, **changes):
        values = model_to_dict(stored(registration))
        values = {name: "" if value is None else value for name, value in values.items()}
        url = reverse("eventregistrations:edit", args=[registration.pk])
        response = panel().post(url, {**values, **changes}, follow=True)
        assert response.redirect_chain, response.context["form"].errors
        return response.text

    return save


def to_pay(event, **fields):
    return EventRegistrationFactory(event=event, **{"payment_amount": 50, **fields})


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def pay(registration, number=1, amount=50, is_test=True):
    record_payment(
        "stripe", f"cs_{number}", f"pi_{number}",
        registration_pk=registration and registration.pk, amount=amount, event_title="Winter ride",
        is_test=is_test,
    )


def book():
    """What each payment has in the book, and if it was a test."""
    found = {}
    for row in MoneyMovement.objects.order_by("pk"):
        key = (row.payment_id or row.transfer_reference, row.is_test)
        found[key] = found.get(key, 0) + int(row.amount)
    return found


def accounts(*period):
    return [int(row.amount) for row in movements_between(*period)]


# ---------------------------------------------------------------------------
# Who says that it was a test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, is_test", [({"livemode": False}, True), ({"livemode": True}, False), ({}, False)]
)
def test_stripe_says_if_it_was_a_test(shop, event, answer, is_test):
    """Not the mode of the site, which can have changed."""
    shop.payment_mode = "live" if is_test else "test"
    shop.save()
    registration, late = to_pay(event), to_pay(event, status="cancelled")
    for number, who in enumerate([registration, late]):
        metadata = SimpleNamespace(registration_id=str(who.pk), event_id=str(event.pk))
        session = SimpleNamespace(
            id=f"cs_{number}", payment_intent=f"pi_{number}", amount_total=5000,
            metadata=metadata, **answer,
        )
        record_stripe_payment(session, [shop.site])

    assert list(MoneyMovement.objects.values_list("is_test", flat=True)) == [is_test] * 2
    assert LatePayment.objects.get().is_test is is_test
    assert stored(registration).is_test_payment is is_test


@pytest.mark.parametrize("mode", ["test", "live"])
def test_for_paypal_it_is_the_account_that_took_the_money(shop, event, paypal, mode):
    PaymentSettings.objects.update(payment_mode=mode)
    registration = to_pay(event, payment_provider="paypal", payment_session_id="O-1")
    paypal.capture = "COMPLETED"

    assert settle_paypal_order(registration, PaymentSettings.objects.get()) == "paid"

    assert MoneyMovement.objects.get().is_test is (mode == "test")
    assert paypal.accounts == [f"paypal_{mode}_id"]


@pytest.mark.parametrize("who", ["paypal", "staff"])
def test_an_order_in_doubt_stays_a_test_when_the_club_opens(event, paypal, who):
    registration = to_pay(event, payment_provider="paypal", payment_session_id="O-1")
    assert settle_paypal_order(registration, PaymentSettings.objects.get()) == "unknown"
    go_live()
    late = LatePayment.objects.get()
    assert late.is_test

    if who == "paypal":
        paypal.capture = "COMPLETED"
        assert ask_paypal_again(late) == "paid"
        # The other account does not know the order.
        assert set(paypal.accounts) == {"paypal_test_id"}
    else:
        assert answer_doubt(late.pk, arrived=True)

    assert MoneyMovement.objects.get().is_test
    assert stored(registration).payment_status == "paid"


def test_an_order_from_before_is_asked_with_the_keys_of_now(event, paypal):
    """Nobody wrote down which keys it had."""
    registration = to_pay(event, payment_provider="paypal", payment_session_id="O-1")
    late = LatePayment.objects.create(
        provider="paypal", session_id="O-1", amount=50, reason="unverified",
        registration=registration, site=Site.objects.get(is_default_site=True),
    )
    paypal.capture = "COMPLETED"

    assert ask_paypal_again(late) == "paid"

    assert paypal.accounts == ["paypal_test_id"]
    assert MoneyMovement.objects.get().is_test


def test_the_migration_finds_the_tests_of_stripe(event):
    """Stripe writes it in the ID of the session. PayPal does not, so those count as real."""
    migration = import_module("apps.events.migrations.0018_payments_with_test_keys")
    for provider, session_id in [
        ("stripe", "cs_test_1"), ("stripe", "cs_live_1"), ("paypal", "cs_test_1"), ("stripe", "x"),
    ]:
        record_payment(provider, session_id, "", amount=50)

    migration.mark(apps, None)

    for model in (MoneyMovement, LatePayment):
        found = model.objects.filter(is_test=True).values_list("provider", "session_id")
        assert list(found) == [("stripe", "cs_test_1")]


# ---------------------------------------------------------------------------
# The accounts
# ---------------------------------------------------------------------------


def test_a_refund_after_the_opening_is_a_test_too(event, clock, edit):
    """The setting of the day of the refund says nothing about the payment."""
    in_the_form, in_the_list = to_pay(event), to_pay(event)
    pay(in_the_form, 1)
    pay(in_the_list, 2)
    pay(to_pay(event), 3, is_test=False)
    go_live()
    clock(2027, 1, 9, 12)

    edit(in_the_form, payment_status="refunded")
    assert cancel_registration(in_the_list.pk, by_the_person=True)
    late = LatePayment.objects.get()
    assert late.is_test
    assert decide(late.pk, "refunded")

    assert book() == {("pi_1", True): 0, ("pi_2", True): 0, ("pi_3", False): 50}
    assert (accounts(*DECEMBER), accounts(*JANUARY)) == ([50], [])


@pytest.fixture()
def ask(panel):
    """The page of the file with these days, and the file if it came."""

    def post(first, last, **fields):
        response = panel().post(FILE, {"first": str(first), "last": str(last), **fields})
        if "attachment" in response.get("Content-Disposition", ""):
            return [
                row[7] for row in load_workbook(BytesIO(response.getvalue())).active.values
            ]
        return BeautifulSoup(response.content, "html.parser")

    return post


def words(page):
    return " ".join(page.find("main").get_text(" ").split())


def test_who_makes_the_file_reads_how_many_are_left_out(event, clock, ask):
    for number, is_test in enumerate([True, True, False]):
        registration = to_pay(event)
        pay(registration, number, is_test=is_test)
    assert decide_all_refunded()  # the same two payments, with two rows more
    clock(2027, 1, 9, 12)

    page = ask(*DECEMBER)

    assert "2 payments from 1 Dec 2026 to 31 Dec 2026 were made with the test keys" in words(page)
    assert "The file is not made yet" in page.select_one('[role="alert"]').get_text()
    assert not ModelLogEntry.objects.filter(action=PAYMENTS_ACTION).exists()
    # The same button again, as the browser sends it.
    told = page.find("input", {"name": "left_out"})["value"]
    assert ask(*DECEMBER, left_out=told) == ["Amount", 50, 50]
    assert ModelLogEntry.objects.get(action=PAYMENTS_ACTION).data["payments"] == 1


def decide_all_refunded():
    for registration in EventRegistration.objects.all():
        if registration.is_test_payment:
            cancel_registration(registration.pk, by_the_person=True)
    return all(decide(late.pk, "refunded") for late in LatePayment.objects.waiting())


def test_other_days_have_another_number(event, clock, ask):
    pay(to_pay(event), 1)
    pay(to_pay(event), 2, is_test=False)
    clock(2027, 1, 9, 12)
    pay(to_pay(event), 3)
    pay(to_pay(event), 4)
    pay(to_pay(event), 5, is_test=False)
    told = ask(*DECEMBER).find("input", {"name": "left_out"})["value"]

    page = ask(*JANUARY, left_out=told)

    assert "2 payments from 1 Jan 2027 to 31 Jan 2027" in words(page)


def test_the_page_says_it_before_the_first_click_too(event, panel, ask):
    pay(to_pay(event), 1)
    pay(to_pay(event), 2, is_test=False)

    page = BeautifulSoup(panel().get(FILE).content, "html.parser")

    assert "1 payment from 1 Jan 2026 to 10 Dec 2026 was made with the test keys" in words(page)
    assert not page.select_one('[role="alert"]')
    sent = {field["name"]: field.get("value", "") for field in page.select("main form input")}
    assert ask(sent["first"], sent["last"], left_out=sent["left_out"]) == ["Amount", 50, 50]


def test_without_tests_the_file_comes_at_once(event, panel, ask):
    pay(to_pay(event), is_test=False)

    assert "test keys" not in panel().get(FILE).text
    assert ask(*DECEMBER) == ["Amount", 50, 50]


def test_only_tests_make_no_file(event, ask):
    pay(to_pay(event))

    page = ask(*DECEMBER)

    assert "there is no file" in words(page)
    assert "1 payment from 1 Dec 2026 to 31 Dec 2026 was made with the test keys" in words(page)


# ---------------------------------------------------------------------------
# What staff see
# ---------------------------------------------------------------------------


def rows_of(page):
    table = BeautifulSoup(page.content, "html.parser").select_one("main table")
    return [" ".join(row.get_text(" ").split()) for row in table.select("tbody tr")]


def test_the_list_says_which_are_tests(event, panel):
    for number, is_test in enumerate([True, False]):
        user = ClubUserFactory(first_name="Tess" if is_test else "Paul")
        pay(to_pay(event, user=user), number, is_test=is_test)
    to_pay(event, user=ClubUserFactory(first_name="Lara"))

    rows = rows_of(panel().get(LIST))
    tests = rows_of(panel().get(LIST + "?test_payment=true"))
    others = rows_of(panel().get(LIST + "?test_payment=false"))

    assert sorted(rows) == sorted(tests + others) and len(others) == 2
    assert ["Tess" in row and "Paid (test)" in row for row in tests] == [True]
    assert not any("Tess" in row or "(test)" in row for row in others)


def test_a_refunded_test_still_says_so(event, panel, edit):
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="refunded")

    [row] = rows_of(panel().get(LIST))

    assert "Refunded (test)" in row


def test_the_list_asks_once_for_all_the_rows(event, panel, django_assert_max_num_queries):
    def questions():
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            panel().get(LIST)
        return len([query for query in queries if "events_moneymovement" in query["sql"]])

    pay(to_pay(event), 1)
    before = questions()
    pay(to_pay(event), 2)
    pay(to_pay(event), 3)

    assert questions() == before


@pytest.mark.parametrize("is_test", [True, False])
def test_the_pages_of_the_registration_say_it(event, panel, is_test):
    registration = to_pay(event)
    pay(registration, is_test=is_test)

    form = panel().get(reverse("eventregistrations:edit", args=[registration.pk])).text
    inspect = panel().get(reverse("eventregistrations:inspect", args=[registration.pk])).text

    assert ("This payment was made with the test keys" in form) is is_test
    assert ("Paid (test)" in inspect) is is_test


def test_the_people_file_says_it(event, panel):
    pay(to_pay(event), 1)
    pay(to_pay(event), 2, is_test=False)

    response = panel().post(f"{LIST}people/?event={event.pk}")

    rows = load_workbook(BytesIO(response.getvalue())).active.values
    assert sorted(row[5] for row in rows) == ["Paid", "Paid (test)", "Payment status"]


def test_the_payments_to_check_say_it(event, panel):
    pay(None, 1)
    pay(None, 2, is_test=False)

    rows = rows_of(panel().get(reverse("events_late_payments")))

    assert [("pi_1" in row, "Test payment" in row) for row in rows] == [(True, True), (False, False)]


# ---------------------------------------------------------------------------
# What the person reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("is_test", [True, False])
def test_the_confirmation_says_that_no_money_has_moved(
    event, client, mailoutbox, is_test, django_capture_on_commit_callbacks
):
    guest, member = to_pay(event, user=None, email="bo@example.org"), to_pay(event)
    mailoutbox.clear()
    NotificationQueue.objects.all().delete()

    with django_capture_on_commit_callbacks(execute=True):
        pay(guest, 1, is_test=is_test)
        pay(member, 2, is_test=is_test)

    client.force_login(member.user)
    texts = [
        mailoutbox[0].body,
        mailoutbox[0].alternatives[0].content,
        NotificationQueue.objects.get().body,
        client.get(guest_url(guest)).text,
        client.get(events_area_url("payment_success", args=[member.pk])).text,
    ]
    assert [NO_MONEY in text for text in texts] == [is_test] * 5
    assert all("50.00 €" in text for text in texts)


# ---------------------------------------------------------------------------
# A test and real money for the same registration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", [50, 20])
def test_what_staff_mark_as_paid_is_all_real(event, edit, amount):
    """Who tried the site before the opening then pays in cash."""
    registration = to_pay(event)
    pay(registration, amount=amount)
    if amount == 50:
        edit(registration, payment_status="pending")
    go_live()

    page = edit(registration, payment_status="paid")

    assert accounts(*DECEMBER) == [50]
    after = stored(registration)
    assert not after.is_test_payment
    assert after.received_amount == 50
    assert ("Amount paid", "50.00 €") in payment_details(after)
    assert "the payment made with the test keys does not count" in page


def test_the_same_with_the_button_for_an_overdue_payment(event):
    registration = to_pay(event)
    pay(registration)
    EventRegistration.objects.update(payment_status="expired")

    assert mark_payment_received(registration.pk)

    assert accounts(*DECEMBER) == [50]
    assert not stored(registration).is_test_payment


def test_a_real_card_after_a_test(event, edit):
    registration = to_pay(event)
    pay(registration, 1)
    edit(registration, payment_status="pending")
    go_live()
    pay(registration, 2, is_test=False)

    after = stored(registration)

    assert not after.is_test_payment
    assert ("Amount paid", "50.00 €") in payment_details(after)
    # The real one goes back, and the test does not make the registration paid.
    assert cancel_registration(registration.pk, by_the_person=True)
    questions = LatePayment.objects.waiting()
    assert set(questions.values_list("payment_id", "is_test")) == {("pi_1", True), ("pi_2", False)}
    assert decide(questions.get(is_test=False).pk, "refunded")
    assert stored(registration).payment_status == "refunded"


def test_staff_can_put_back_a_refund_of_a_test(event, edit):
    registration = to_pay(event)
    pay(registration)
    edit(registration, payment_status="refunded")

    edit(registration, payment_status="paid")

    assert book() == {("pi_1", True): 50}
    assert stored(registration).is_test_payment
    assert MoneyMovement.objects.filter(is_test=False).count() == 0


def test_the_provider_can_say_it_twice(event):
    registration = to_pay(event)
    pay(registration)
    pay(registration)

    assert MoneyMovement.objects.count() == 1
    assert stored(registration).received_amount == Decimal(50)
    assert not LatePayment.objects.exists()
