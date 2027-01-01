"""The file with the people of an event: who can have it, whose registrations, what is in it."""

from datetime import UTC, datetime
from io import BytesIO

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.urls import reverse
from openpyxl import load_workbook
from wagtail.models import PageLogEntry

from apps.events.models import EventRegistration
from apps.events.views_export import PEOPLE_ACTION
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    translate,
)
from apps.members.models import ClubUser

pytestmark = pytest.mark.django_db

URL = "/admin/eventregistrations/people/"
HEADINGS = [
    "Name",
    "Status",
    "People",
    "Guest names",
    "Passenger",
    "Payment status",
    "Payment amount",
    "Notes",
]


@pytest.fixture
def staff(client):
    """Sign in somebody who opens the admin and has these permissions too."""

    def sign_in(*codenames):
        user = ClubUserFactory(is_staff=True)
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture
def secretary(staff):
    return staff("view_eventregistration", "export_eventregistration")


@pytest.fixture
def event():
    return EventPageFactory(
        title="Winter ride", start_date=datetime(2027, 2, 1, 9, tzinfo=UTC)
    )


@pytest.fixture
def file(secretary):
    """The rows of the file, without the headings. Every cell as it is."""

    def rows(event, **filters):
        query = "&".join(f"{name}={value}" for name, value in filters.items())
        response = secretary.post(f"{URL}?event={event.pk}&{query}")
        assert response.status_code == 200
        headings, *cells = load_workbook(BytesIO(response.getvalue())).active.iter_rows()
        assert [cell.value for cell in headings] == HEADINGS
        return [dict(zip(HEADINGS, row, strict=True)) for row in cells]

    return rows


def names(rows):
    return {row["Name"].value for row in rows}


@pytest.mark.parametrize("missing", ["export_eventregistration", "view_eventregistration"])
def test_without_the_two_permissions_there_is_no_file(staff, event, missing):
    EventRegistrationFactory(event=event)
    both = {"export_eventregistration", "view_eventregistration"}
    client = staff(*both - {missing})

    for response in (client.get(URL), client.post(f"{URL}?event={event.pk}")):
        assert (response.status_code, response.url) == (302, reverse("wagtailadmin_home"))
    assert not PageLogEntry.objects.filter(action=PEOPLE_ACTION).exists()


def test_the_file_of_the_payments_does_not_open_this_one(staff, event):
    EventRegistrationFactory(event=event)
    client = staff("view_eventregistration", "export_payments")

    assert client.post(f"{URL}?event={event.pk}").status_code == 302


def test_the_button_keeps_the_filters_of_the_list(secretary, staff, event):
    EventRegistrationFactory(event=event)
    index = reverse("eventregistrations:index")

    page = BeautifulSoup(
        secretary.get(f"{index}?event={event.pk}&status=registered&p=1").content, "html.parser"
    )
    [button] = page.select(f'a[href^="{URL}"]')
    assert button["href"] == f"{URL}?event={event.pk}&status=registered"
    text = secretary.get(button["href"]).text
    assert "The file holds 1 registration for Winter ride." in " ".join(text.split())

    ClubUser.objects.filter(is_staff=True).delete()
    assert URL not in staff("view_eventregistration").get(index).text


def test_first_the_person_chooses_the_event(secretary, event):
    EventRegistrationFactory(event=event)

    for response in (secretary.get(URL), secretary.post(URL), secretary.post(f"{URL}?event=999")):
        assert "First choose the event" in response.text
        assert "attachment" not in response.get("Content-Disposition", "")
    assert not PageLogEntry.objects.filter(action=PEOPLE_ACTION).exists()


def test_only_the_people_of_this_event_in_any_language(file, event):
    other = EventPageFactory(title="Summer ride")
    for page, name in [(event, "Ada"), (translate(event, "it"), "Bruna"), (other, "Carla")]:
        EventRegistrationFactory(event=page, user=None, email="g@example.org", first_name=name)

    assert names(file(event)) == {"Ada", "Bruna"}


def test_the_list_offers_each_event_once(secretary, event):
    EventPageFactory(title="Nobody comes")
    for page in (event, translate(event, "it")):
        EventRegistrationFactory(event=page)

    page = BeautifulSoup(
        secretary.get(reverse("eventregistrations:index")).content, "html.parser"
    )

    options = page.select('select[name="event"] option[value]:not([value=""])')
    assert [option.get_text(strip=True) for option in options] == ["Winter ride, 1 Feb 2027"]


def test_the_filters_of_the_list_count(file, event):
    for name, status in [("Ada", "registered"), ("Bruna", "cancelled")]:
        EventRegistrationFactory(
            event=event, user=None, email="g@example.org", first_name=name, status=status
        )

    assert names(file(event)) == {"Ada", "Bruna"}
    assert names(file(event, status="registered")) == {"Ada"}


def test_a_registration_as_the_organisers_read_it(file, event):
    EventRegistrationFactory(
        event=event,
        user=ClubUserFactory(first_name="Ada", last_name="Rossi", display_name=""),
        guests=2,
        guest_names="Bruna\nCarla",
        has_passenger=True,
        passenger_first_name="Dino",
        passenger_last_name="Verdi",
        passenger_phone="+39 340 7654321",
        passenger_email="dino@example.org",
        payment_amount=50,
        notes="I arrive late",
    )

    [row] = file(event)

    assert {name: cell.value for name, cell in row.items()} == {
        "Name": "Ada Rossi",
        "Status": "Registered",
        "People": 4,
        "Guest names": "Bruna\nCarla",
        "Passenger": "Dino Verdi",
        "Payment status": "Pending",
        "Payment amount": 50,
        "Notes": "I arrive late",
    }


def test_the_passenger_can_be_a_member_or_have_no_name(file, event):
    member = ClubUserFactory(first_name="Elsa", last_name="Neri", display_name="")
    EventRegistrationFactory(event=event, has_passenger=True, passenger_member=member)
    EventRegistrationFactory(event=event, has_passenger=True)
    EventRegistrationFactory(event=event)

    assert {row["Passenger"].value for row in file(event)} == {"Elsa Neri", "Yes", None}


@pytest.mark.parametrize("field", ["first_name", "guest_names", "passenger_first_name", "notes"])
def test_what_people_wrote_is_never_a_formula(file, event, field):
    text = '=HYPERLINK("http://evil.test")'
    values = {"first_name": "Ada", "has_passenger": True, field: text}
    EventRegistrationFactory(event=event, user=None, email="g@example.org", **values)

    [row] = file(event)

    [cell] = [cell for cell in row.values() if cell.value == text]
    assert (cell.data_type, cell.number_format) == ("s", "@")


def test_the_site_writes_down_who_did_it(secretary, event, admin_client):
    EventRegistrationFactory.create_batch(2, event=event)

    response = secretary.post(f"{URL}?event={event.pk}")

    assert "winter-ride-2027-02-01.xlsx" in response["Content-Disposition"]
    entry = PageLogEntry.objects.get(action=PEOPLE_ACTION)
    assert (entry.page_id, entry.data) == (event.pk, {"registrations": 2})
    report = admin_client.get("/admin/reports/site-history/").text
    assert "Exported the people of the event: 2 registrations" in report


def test_a_longer_list_needs_no_more_queries(secretary, event, django_assert_max_num_queries):
    for _number in range(20):
        EventRegistrationFactory(
            event=event, has_passenger=True, passenger_member=ClubUserFactory()
        )
    assert EventRegistration.objects.count() == 20

    with django_assert_max_num_queries(25):
        secretary.post(f"{URL}?event={event.pk}")
