"""The staff export the list of the members: who can, what is in the file, who did it."""

from datetime import date
from io import BytesIO

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from wagtail.models import ModelLogEntry

from apps.factories import ClubUserFactory, ImageFactory, ProductFactory
from apps.members import deletion
from apps.members.models import ClubUser
from apps.members.views_list import ACTION, COLUMNS

pytestmark = pytest.mark.django_db

URL = "/admin/clubusers/export/"


@pytest.fixture
def staff(client):
    """Sign in somebody who opens the admin and has these permissions too."""

    def sign_in(*codenames):
        user = ClubUserFactory(username="secretary", first_name="", last_name="")
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture
def secretary(staff):
    return staff("view_clubuser", "export_clubuser")


def rows_of(response):
    """The table of the file, without the headings. Every cell as it is."""
    sheet = load_workbook(BytesIO(response.getvalue())).active
    _headings, *rows = sheet.iter_rows()
    return [dict(zip(COLUMNS, row, strict=True)) for row in rows]


def page_of(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


@pytest.mark.parametrize("missing", ["export_clubuser", "view_clubuser"])
def test_without_the_two_permissions_there_is_no_file(staff, missing):
    client = staff(*{"export_clubuser", "view_clubuser"} - {missing})

    for response in (client.get(URL), client.post(URL)):
        assert response.status_code == 302
        assert response.url == reverse("wagtailadmin_home")
    assert not ModelLogEntry.objects.filter(action=ACTION).exists()


def test_the_list_has_the_button_only_for_who_can(staff):
    link = f'href="{URL}?q=rossi"'
    client = staff("view_clubuser")
    assert link not in client.get("/admin/clubusers/?q=rossi").content.decode()

    ClubUser.objects.get().user_permissions.add(
        Permission.objects.get(codename="export_clubuser")
    )

    assert link in client.get("/admin/clubusers/?q=rossi").content.decode()
    # The part of the page that changes when somebody chooses a filter.
    assert link in client.get(
        "/admin/clubusers/results/?q=rossi&_w_filter_fragment=1"
    ).content.decode()


def test_nobody_has_the_permission_until_a_superuser_gives_it(admin_client):
    permission = Permission.objects.get(codename="export_clubuser")
    assert not Group.objects.filter(permissions=permission).exists()

    form = page_of(admin_client.get("/admin/groups/new/"))

    assert form.select(f'input[name="permissions"][value="{permission.pk}"]')


def test_the_file_has_what_the_club_needs_and_no_more(secretary):
    ClubUserFactory(
        first_name="Ada",
        last_name="Rossi",
        email="ada@example.com",
        phone="+39 0341 123456",
        card_number="CARD-7",
        card_status="suspended",
        card_status_reason="SECRET reason",
        membership_expiry=date(2027, 12, 31),
        bio="SECRET bio",
        aid_notes="SECRET notes",
        aid_coordinates="45.1,9.1",
        photo=ImageFactory(title="SECRET photo"),
    ).products.add(ProductFactory(name="Full"), ProductFactory(name="Partner"))

    response = secretary.post(f"{URL}?q=Rossi")

    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert f"members-{timezone.localdate():%Y-%m-%d}.xlsx" in response["Content-Disposition"]
    [row] = rows_of(response)
    values = {name: cell.value for name, cell in row.items()}
    assert values["first_name"] == "Ada"
    assert values["phone"] == "+39 0341 123456"
    assert values["membership_expiry"].date() == date(2027, 12, 31)
    assert values["card_status"] == "Suspended"
    assert set(values["products"].split(", ")) == {"Full", "Partner"}
    everything = str(values)
    assert "SECRET" not in everything and "45.1" not in everything


def test_who_has_no_card_has_no_status(secretary):
    ClubUserFactory(last_name="Rossi")

    [row] = rows_of(secretary.post(f"{URL}?q=Rossi"))

    assert row["card_status"].value is None


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t="])
def test_a_text_never_runs_as_a_formula(secretary, start):
    text = f"{start}HYPERLINK(1)"
    ClubUserFactory(last_name="Rossi", address=text, city=f"Lecco\x0b{text}")

    [row] = rows_of(secretary.post(f"{URL}?q=Rossi"))

    assert row["address"].value == text
    assert row["address"].data_type == "s"
    # The format "text": a program that edits the cell does not read it again as a formula.
    assert row["address"].number_format == "@"
    assert row["city"].value == f"Lecco{text}"


def test_the_file_follows_the_filters_of_the_list(secretary):
    ClubUserFactory(last_name="Bianchi", show_in_directory=True)
    ClubUserFactory(last_name="Rossi", show_in_directory=True)
    ClubUserFactory(last_name="Verdi", show_in_directory=False)

    page = page_of(secretary.get(f"{URL}?show_in_directory=true"))
    form = page.find("button", string="Download the file").find_parent("form")
    assert "2 people" in page.get_text()
    assert not form.get("action"), "the filters stay in the address"
    chosen = rows_of(secretary.post(f"{URL}?show_in_directory=true&ordering=-last_name"))
    everybody = rows_of(secretary.post(URL))

    assert [row["last_name"].value for row in chosen] == ["Rossi", "Bianchi"]
    assert len(everybody) == 4


def test_an_empty_list_has_no_file(secretary):
    page = page_of(secretary.get(f"{URL}?q=nobody"))

    assert not page.find("button", string="Download the file")


def test_the_page_says_that_the_data_are_personal(secretary):
    text = page_of(secretary.get(URL)).get_text()

    assert "personal data" in text
    assert "Membership expiry" in text
    assert not ModelLogEntry.objects.filter(action=ACTION).exists()


def test_the_site_writes_down_who_did_it_and_how_many_people(secretary, admin_client):
    ClubUserFactory.create_batch(2, last_name="Rossi")

    secretary.post(f"{URL}?q=Rossi")

    entry = ModelLogEntry.objects.get(action=ACTION)
    assert entry.user.username == "secretary"
    assert entry.data == {"members": 2}
    report = page_of(admin_client.get("/admin/reports/site-history/")).get_text(" ", strip=True)
    assert "Exported the list of members: 2 people" in report


def test_the_note_stays_when_the_account_of_who_did_it_is_deleted(secretary, admin_user):
    secretary.post(URL)
    [exporter] = ModelLogEntry.objects.filter(action=ACTION).values_list("user_id", flat=True)

    deletion.delete(exporter, by=admin_user)

    entry = ModelLogEntry.objects.get(action=ACTION)
    assert entry.user_id == exporter
    assert entry.data["members"] > 0


def test_a_longer_list_needs_no_more_queries(secretary, django_assert_max_num_queries):
    plan = ProductFactory()
    for member in ClubUserFactory.create_batch(30):
        member.products.add(plan)

    with django_assert_max_num_queries(20):
        secretary.post(URL)
