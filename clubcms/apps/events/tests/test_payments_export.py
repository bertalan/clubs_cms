"""The file with the payments of a period: who can have it, and that no payment is missing."""

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from openpyxl import load_workbook
from wagtail.models import ModelLogEntry, Page, Site

from apps.events.accounts import COLUMNS
from apps.events.cancellations import cancel_registration
from apps.events.models import LatePayment, MoneyMovement
from apps.events.payment import decide, record_payment
from apps.events.transfers import mark_payment_received
from apps.events.views_export import PAYMENTS_ACTION
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.members.models import ClubUser
from apps.website.models import SiteSettings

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
        site=Site.objects.get(is_default_site=True),
    )


def movements(rows):
    """Without the total at the end."""
    return rows[:-1]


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
    assert "First day: 1 Dec 2026. Last day: 31 Dec 2026. 1 payment" in report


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

    assert [row["Payment ID"].value for row in movements(file(DECEMBER))] == ["pay_1"]
    assert {row["Payment ID"].value for row in movements(file(JANUARY))} == {"pay_2", "pay_3"}


# ---------------------------------------------------------------------------
# What is in the file. What is in the book: test_ledger.py
# ---------------------------------------------------------------------------


def test_a_payment_as_the_accountant_reads_it(file, event):
    member = ClubUserFactory(
        first_name="Ada", last_name="Rossi", display_name="", card_number="RC-2026-0042"
    )
    pay(to_pay(event, user=member), amount=Decimal("52.50"))

    row, total = file()

    assert values(row) == {
        "Day": TENTH,
        "Site": MoneyMovement.objects.get().site_name,
        "Event": "Winter ride",
        "Day of the event": date(2027, 2, 1),
        "Name": "Ada Rossi",
        "Membership card number": "RC-2026-0042",
        "Movement": "Received",
        "Amount": 52.5,
        "Payment provider": "Stripe",
        "Payment ID": "pay_1",
        "Payment reference": None,
        "Written down on": TENTH,
        "Notes": None,
    }
    assert row["Site"].value
    assert (total["Movement"].value, total["Amount"].value) == ("Total", 52.5)
    assert {cell.number_format for cell in (row["Amount"], total["Amount"])} == {"0.00"}


def test_a_transfer_and_cash_are_there_too(file, event):
    transfer = to_pay(event, payment_provider="bank_transfer", payment_reference="EVT-1-1-T")
    cash = to_pay(event, payment_status="expired")
    for registration in (transfer, cash):
        assert mark_payment_received(registration.pk)

    found = {
        (row["Payment provider"].value, row["Payment reference"].value)
        for row in movements(file())
    }

    assert found == {("Bank Transfer", "EVT-1-1-T"), ("Paid outside the site", None)}


def test_a_refund_is_below_zero_in_its_own_month(file, event, clock):
    registration = to_pay(event)
    pay(registration)
    december = [values(row) for row in file()]
    clock(2027, 1, 9, 12)
    cancel_registration(registration.pk, by_the_person=True)
    assert file(JANUARY) == []

    assert decide(LatePayment.objects.get().pk, "refunded")

    assert [values(row) for row in file()] == december
    row, total = (values(row) for row in file(JANUARY))
    assert (row["Day"], row["Movement"]) == (date(2027, 1, 9), "Refunded")
    assert (row["Amount"], total["Amount"]) == (-50, -50)
    assert file({"first": "2026-12-01", "last": "2027-01-31"})[-1]["Amount"].value == 0


def test_money_without_a_registration_of_its_own(file, event):
    """A second payment, one that is not enough, and one that nobody knows."""
    twice, little = to_pay(event), to_pay(event)
    pay(twice, 1)
    pay(twice, 2)
    pay(little, 3, amount=20)
    pay(None, 4)

    *rows, total = file()

    rows = {row["Payment ID"].value: values(row) for row in rows}
    assert {pk: row["Amount"] for pk, row in rows.items()} == {
        "pay_1": 50,
        "pay_2": 50,
        "pay_3": 20,
        "pay_4": 50,
    }
    assert (rows["pay_4"]["Event"], rows["pay_4"]["Name"]) == ("Winter ride", None)
    assert total["Amount"].value == 170


def test_two_sites_have_a_total_each(file, event):
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=Page(title="Second club", slug="second-club"))
    second = Site.objects.create(hostname="second.example", port=80, root_page=home)
    SiteSettings.objects.update_or_create(site=second, defaults={"site_name": "Second"})
    pay(to_pay(event), 1)
    pay(to_pay(EventPageFactory(title="Other ride", parent=home)), 2, amount=70)

    *rows, one, two, both = (values(row) for row in file())

    first = rows[0]["Site"]
    assert {row["Event"]: row["Site"] for row in rows} == {
        "Winter ride": first,
        "Other ride": "Second",
    }
    assert {row["Site"]: row["Amount"] for row in (one, two)} == {first: 50, "Second": 70}
    assert (both["Site"], both["Movement"], both["Amount"]) == (None, "Total", 120)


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


def test_the_accountant_reads_that_an_old_day_is_not_sure(file, event):
    pay(to_pay(event))
    MoneyMovement.objects.update(day_is_known=False)

    [row] = movements(file())

    assert values(row)["Notes"] == "Older payment: the day is not sure."


@pytest.mark.parametrize("name", ['=HYPERLINK("http://evil.test")', "+1", "-1", "@SUM(A1)"])
def test_what_people_wrote_is_never_a_formula(file, event, name):
    pay(to_pay(event, user=None, email="guest@example.org", first_name=name))

    [row] = movements(file())

    assert (row["Name"].data_type, row["Name"].value) == ("s", name)
    assert row["Name"].number_format == "@"


def test_a_longer_file_needs_no_more_queries(treasurer, event, django_assert_max_num_queries):
    for number in range(20):
        pay(to_pay(event), number)
        pay(to_pay(event, status="cancelled"), number + 100)

    with django_assert_max_num_queries(25):
        treasurer.post(URL, DECEMBER)
