"""The file with the payments of a period: who can have it, and that no payment is missing."""

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from openpyxl import load_workbook
from wagtail.models import ModelLogEntry

from apps.events.accounts import COLUMNS
from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import decide, record_payment
from apps.events.transfers import mark_payment_received
from apps.events.views_export import PAYMENTS_ACTION
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.members.models import ClubUser

pytestmark = pytest.mark.django_db

URL = "/admin/eventregistrations/payments/"
DECEMBER = {"first": "2026-12-01", "last": "2026-12-31"}
JANUARY = {"first": "2027-01-01", "last": "2027-01-31"}
TENTH = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    def move(*moment):
        now = datetime(*moment, tzinfo=UTC)
        monkeypatch.setattr("django.utils.timezone.now", lambda: now)

    move(2026, 12, 10, 12)
    return move


@pytest.fixture
def staff(client):
    """Sign in somebody who opens the admin and has these permissions too."""

    def sign_in(*codenames):
        user = ClubUserFactory(username="treasurer", is_staff=True)
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture
def treasurer(staff):
    return staff("view_eventregistration", "export_payments")


@pytest.fixture
def file(treasurer):
    """The rows of the file of a period, without the headings. Every cell as it is."""

    def rows(period=DECEMBER):
        # The clock moves, and the session would be over.
        treasurer.force_login(ClubUser.objects.get(username="treasurer"))
        response = treasurer.post(URL, period)
        assert response.status_code == 200
        if "attachment" not in response.get("Content-Disposition", ""):
            return []
        headings, *cells = load_workbook(BytesIO(response.getvalue())).active.iter_rows()
        names = [str(name) for name in COLUMNS]
        assert [cell.value for cell in headings] == names
        return [dict(zip(names, row, strict=True)) for row in cells]

    return rows


@pytest.fixture
def event():
    return EventPageFactory(
        title="Winter ride", base_fee=50, start_date=datetime(2027, 2, 1, 9, tzinfo=UTC)
    )


def to_pay(event, **fields):
    fields.setdefault("payment_amount", 50)
    return EventRegistrationFactory(event=event, **fields)


def pay(registration, number=1, amount=50, provider="stripe"):
    record_payment(
        provider,
        f"session_{number}",
        f"pay_{number}",
        registration_pk=registration and registration.pk,
        amount=amount,
        event_title="Winter ride",
    )


def values(row):
    """What the cells say, with the days as days."""
    return {
        name: cell.value.date() if isinstance(cell.value, datetime) else cell.value
        for name, cell in row.items()
    }


# ---------------------------------------------------------------------------
# Who can have it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["export_payments", "view_eventregistration"])
def test_without_the_two_permissions_there_is_no_file(staff, event, missing):
    pay(to_pay(event))
    client = staff(*{"export_payments", "view_eventregistration"} - {missing})

    for response in (client.get(URL), client.post(URL, DECEMBER)):
        assert (response.status_code, response.url) == (302, reverse("wagtailadmin_home"))
    assert not ModelLogEntry.objects.filter(action=PAYMENTS_ACTION).exists()


def test_only_who_can_have_it_finds_the_button(staff):
    index = reverse("eventregistrations:index")

    assert URL not in staff("view_eventregistration").get(index).text
    ClubUser.objects.all().delete()
    assert URL in staff("view_eventregistration", "export_payments").get(index).text


def test_a_group_can_have_the_permission(admin_client):
    page = admin_client.get(reverse("wagtailusers_groups:add")).text

    assert "Can export the payments for the accountant" in page
    assert not Group.objects.filter(permissions__codename="export_payments").exists()


def test_the_site_writes_down_who_did_it_and_for_which_days(treasurer, event, admin_client):
    pay(to_pay(event))

    response = treasurer.post(URL, DECEMBER)

    assert "payments-2026-12-01-2026-12-31.xlsx" in response["Content-Disposition"]
    assert "no-store" in response["Cache-Control"]
    entry = ModelLogEntry.objects.get(action=PAYMENTS_ACTION)
    assert entry.user.username == "treasurer"
    # About the site: an entry about the treasurer goes away with the account.
    assert entry.content_type.model == "site"
    assert entry.data == {"payments": 1, "first": "2026-12-01", "last": "2026-12-31"}
    report = admin_client.get("/admin/reports/site-history/").text
    assert "Exported the payments from 1 Dec 2026 to 31 Dec 2026: 1 payment" in report


# ---------------------------------------------------------------------------
# The days
# ---------------------------------------------------------------------------


def test_the_page_starts_with_this_year(treasurer):
    page = BeautifulSoup(treasurer.get(URL).content, "html.parser")

    fields = {field["name"]: field["value"] for field in page.select("input[type=date]")}
    assert fields == {"first": "2026-01-01", "last": "2026-12-10"}


@pytest.mark.parametrize(
    "period, name",
    [
        ({"first": "2026-12-31", "last": "2026-12-01"}, "last"),
        ({"first": "", "last": "2026-12-01"}, "first"),
        ({"first": "2026-12-01", "last": "soon"}, "last"),
    ],
)
def test_wrong_days_make_no_file_and_the_field_says_why(treasurer, period, name):
    page = BeautifulSoup(treasurer.post(URL, period).content, "html.parser")

    field = page.find("input", {"name": name})
    assert page.select_one('[role="alert"]').find("a", href=f"#{field['id']}")
    errors = [page.find(id=pk) for pk in field["aria-describedby"].split()]
    assert any(error and error.get_text(strip=True) for error in errors)
    assert not ModelLogEntry.objects.filter(action=PAYMENTS_ACTION).exists()


def test_without_payments_there_is_no_file(treasurer, event):
    to_pay(event)  # not paid yet
    to_pay(event, payment_amount=0, payment_status="paid", payment_provider="free")

    response = treasurer.post(URL, DECEMBER)

    assert "No payment arrived or went back in these days" in response.text
    assert not ModelLogEntry.objects.filter(action=PAYMENTS_ACTION).exists()


def test_the_days_are_those_of_here(file, event, clock):
    """Half past eleven in the evening in Greenwich is already January in Rome."""
    clock(2026, 12, 31, 22, 30)
    pay(to_pay(event), 1)
    clock(2026, 12, 31, 23, 30)
    pay(to_pay(event), 2)
    pay(None, 3)

    assert [row["Payment reference"].value for row in file(DECEMBER)] == ["pay_1"]
    assert {row["Payment reference"].value for row in file(JANUARY)} == {"pay_2", "pay_3"}


# ---------------------------------------------------------------------------
# What is in the file
# ---------------------------------------------------------------------------


def test_a_payment_as_the_accountant_reads_it(file, event):
    member = ClubUserFactory(first_name="Ada", last_name="Rossi", display_name="")
    pay(to_pay(event, user=member), amount=Decimal("52.50"))

    [row] = file()

    assert values(row) == {
        "Paid on": TENTH,
        "Event": "Winter ride",
        "Name": "Ada Rossi",
        "Amount expected": 50,
        "Amount received": 52.5,
        "Payment provider": "Stripe",
        "Payment reference": "pay_1",
        "Payment status": "Paid",
        "Amount refunded": None,
        "Refunded on": None,
        "Registered at": TENTH,
        "Notes": None,
    }
    assert row["Amount received"].number_format == "0.00"


def test_a_transfer_and_cash_are_there_too(file, event):
    transfer = to_pay(event, payment_provider="bank_transfer", payment_reference="EVT-1-1-T")
    cash = to_pay(event, payment_status="expired")
    for registration in (transfer, cash):
        assert mark_payment_received(registration.pk)

    found = {(r["Payment provider"].value, r["Payment reference"].value) for r in file()}

    assert found == {("Bank Transfer", "EVT-1-1-T"), ("Paid outside the site", None)}


def test_a_refund_is_in_the_file_of_both_periods(file, event, clock):
    registration = to_pay(event)
    pay(registration)
    clock(2027, 1, 9, 12)
    cancel_registration(registration.pk, by_the_person=True)

    [row] = file()
    assert values(row)["Notes"] == "Cancelled"
    assert values(row)["Amount refunded"] is None
    assert file(JANUARY) == []

    assert decide(LatePayment.objects.get().pk, "refunded")

    for period in (DECEMBER, JANUARY):
        [row] = file(period)
        row = values(row)
        assert (row["Paid on"], row["Refunded on"]) == (TENTH, date(2027, 1, 9))
        assert (row["Payment status"], row["Amount refunded"]) == ("Refunded", 50)


def test_money_without_a_registration_of_its_own(file, event):
    """A second payment, one that is not enough, and one that nobody knows."""
    twice, little = to_pay(event), to_pay(event)
    pay(twice, 1)
    pay(twice, 2)
    pay(little, 3, amount=20)
    pay(None, 4)

    rows = {row["Payment reference"].value: values(row) for row in file()}

    assert set(rows) == {"pay_1", "pay_2", "pay_3", "pay_4"}
    assert rows["pay_2"]["Amount expected"] is None
    assert rows["pay_2"]["Notes"] == "The registration was already paid."
    assert (rows["pay_3"]["Amount expected"], rows["pay_3"]["Amount received"]) == (50, 20)
    assert (rows["pay_4"]["Event"], rows["pay_4"]["Name"]) == ("Winter ride", None)


def test_a_payment_accepted_by_staff_is_there_once(file, event):
    registration = to_pay(event)
    pay(registration, amount=20)
    assert decide(LatePayment.objects.get().pk, "kept")

    [row] = file()

    assert values(row)["Amount received"] == 20


@pytest.mark.parametrize("decision", ["", "refunded", "kept"])
def test_money_for_a_cancelled_registration_is_there_once(file, event, decision):
    registration = to_pay(event, status="cancelled")
    pay(registration)
    late = LatePayment.objects.get()
    if decision:
        assert decide(late.pk, decision)

    assert len(file()) == 1


def test_cash_and_then_the_provider_are_two_rows(file, event):
    """The registration still has the session of the provider."""
    registration = to_pay(event, payment_provider="stripe", payment_session_id="session_1")
    EventRegistration.objects.update(payment_status="paid", paid_on=TENTH)
    pay(registration, 1)

    assert LatePayment.objects.get().reason == "paid"
    assert len(file()) == 2


def test_who_paid_again_after_a_refund_has_two_rows(file, event):
    registration = to_pay(event, payment_status="paid", paid_on=TENTH)
    cancel_registration(registration.pk, by_the_person=True)
    assert decide(LatePayment.objects.get().pk, "refunded")
    EventRegistration.objects.update(status="registered", payment_status="paid")

    assert sorted(values(row)["Payment status"] for row in file()) == ["Paid", "Refunded"]


def test_the_payment_stays_when_the_person_or_the_registration_goes(
    file, event, django_capture_on_commit_callbacks
):
    forgotten, deleted = to_pay(event), to_pay(event)
    pay(forgotten, 1)
    pay(deleted, 2)
    EventRegistration.objects.filter(pk=forgotten.pk).update(user=None)
    with django_capture_on_commit_callbacks(execute=True):
        EventRegistration.objects.get(pk=deleted.pk).delete()

    rows = {row["Payment reference"].value: values(row) for row in file()}

    assert set(rows) == {"pay_1", "pay_2"}
    assert [row["Name"] for row in rows.values()] == [None, None]
    assert [row["Paid on"] for row in rows.values()] == [TENTH, TENTH]


def test_money_in_doubt_is_not_there(file, event):
    registration = to_pay(event)
    LatePayment.objects.create(
        provider="paypal",
        session_id="ORDER-1",
        amount=50,
        registration=registration,
        reason="unverified",
    )

    assert file() == []


def test_a_payment_without_a_day_is_there_by_the_day_of_the_registration(file, event):
    """From before the site wrote it down: the accountant sees that the day is missing."""
    to_pay(event, payment_status="paid", payment_provider="stripe", payment_id="pay_old")

    [row] = file()

    assert values(row)["Paid on"] is None
    assert values(row)["Registered at"] == TENTH


@pytest.mark.parametrize("name", ['=HYPERLINK("http://evil.test")', "+1", "-1", "@SUM(A1)"])
def test_what_people_wrote_is_never_a_formula(file, event, name):
    pay(to_pay(event, user=None, email="guest@example.org", first_name=name))

    [row] = file()

    assert (row["Name"].data_type, row["Name"].value) == ("s", name)
    assert row["Name"].number_format == "@"


def test_a_longer_file_needs_no_more_queries(treasurer, event, django_assert_max_num_queries):
    for number in range(20):
        pay(to_pay(event), number)
        pay(to_pay(event, status="cancelled"), number + 100)

    with django_assert_max_num_queries(25):
        treasurer.post(URL, DECEMBER)
