"""The registrations as staff read and write them in the panel."""

from datetime import UTC, datetime

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.forms import model_to_dict
from django.urls import reverse

from apps.events import ledger
from apps.events.models import EventRegistration, MoneyMovement
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory

pytestmark = pytest.mark.django_db

LIST = "eventregistrations:index"


@pytest.fixture
def event():
    return EventPageFactory(title="Winter ride", base_fee=50)


@pytest.fixture
def office(client):
    """Who keeps the registrations, and nothing else."""
    person = ClubUserFactory(username="office", is_staff=True)
    names = ["access_admin", "view_eventregistration", "add_eventregistration"]
    names.append("change_eventregistration")
    person.user_permissions.add(*Permission.objects.filter(codename__in=names))
    client.force_login(person)
    return client


def soup(answer):
    return BeautifulSoup(answer.content, "html.parser")


def values_of(registration, **changes):
    values = model_to_dict(registration)
    values = {name: "" if value is None else value for name, value in values.items()}
    return values | changes


def save(client, registration, **changes):
    address = reverse("eventregistrations:edit", args=[registration.pk])
    return client.post(address, values_of(registration, **changes))


def add(client, event, **changes):
    member = ClubUserFactory()
    new = EventRegistration(event=event, user=member)
    address = reverse("eventregistrations:add")
    return member, client.post(address, values_of(new, **changes))


def errors(answer):
    return answer.context["form"].errors


# ---------------------------------------------------------------------------
# Paid, with no amount
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["", "bank_transfer", "stripe"])
def test_paid_with_no_amount_is_not_saved_and_staff_read_what_to_do(office, event, provider):
    registration = EventRegistrationFactory(event=event, payment_amount=0)

    answer = save(office, registration, payment_status="paid", payment_provider=provider)

    assert answer.status_code == 200
    assert list(errors(answer)) == ["payment_amount"]
    assert "choose Free in Payment provider" in errors(answer)["payment_amount"][0]
    registration.refresh_from_db()
    assert registration.payment_status == "pending"


def test_a_new_registration_paid_with_no_amount_is_not_saved(office, event):
    member, answer = add(office, event, payment_status="paid")

    assert list(errors(answer)) == ["payment_amount"]
    assert not member.event_registrations.exists()


def test_the_error_belongs_to_the_field(office, event):
    _member, answer = add(office, event, payment_status="paid")

    field = soup(answer).find(id="id_payment_amount")
    described = field["aria-describedby"].split()
    text = " ".join(soup(answer).find(id=each).get_text(" ") for each in described)
    assert "choose Free in Payment provider" in text
    assert field["aria-invalid"] == "true"


@pytest.mark.parametrize("amount", [0, 50])
def test_a_place_for_free_is_saved(office, event, amount):
    free = {"payment_status": "paid", "payment_provider": "free", "payment_amount": amount}
    registration = EventRegistrationFactory(event=event, payment_amount=amount)

    assert save(office, registration, **free).status_code == 302
    member, answer = add(office, event, **free)

    assert answer.status_code == 302
    assert member.event_registrations.get().payment_status == "paid"
    assert not MoneyMovement.objects.exists()


def test_paid_with_its_amount_is_in_the_book(office, event):
    _member, answer = add(office, event, payment_status="paid", payment_amount=50)

    assert answer.status_code == 302
    assert MoneyMovement.objects.get().amount == 50


def test_an_old_one_without_an_amount_does_not_stop_who_changes_something_else(office, event):
    registration = EventRegistrationFactory(event=event, payment_amount=0, payment_status="paid")

    answer = save(office, registration, notes="Comes late")

    assert answer.status_code == 302
    registration.refresh_from_db()
    assert registration.notes == "Comes late"


def test_who_has_paid_already_can_get_another_price(office, event):
    """The money is in the book, and the page says that it is more than the price."""
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_status="paid"
    )
    assert ledger.held_for(registration) == 50

    answer = save(office, registration, payment_amount=0)

    assert answer.status_code == 302
    assert "50.00 € written down as received" in office.get(answer.url).text


# ---------------------------------------------------------------------------
# Who comes, in the list
# ---------------------------------------------------------------------------


def rows(client):
    table = soup(client.get(reverse(LIST))).select_one("table.listing")
    headings = [cell.get_text(" ", strip=True) for cell in table.select("thead th")]
    return [
        dict(zip(headings, [cell.get_text("\n", strip=True) for cell in row.select("td")]))
        for row in table.select("tbody tr")
    ]


def test_the_list_has_the_name_of_who_has_no_account(office, event):
    EventRegistrationFactory(
        event=event, user=None, first_name="Greta", last_name="Verdi", email="greta@example.org"
    )

    [row] = rows(office)

    name = next(text for heading, text in row.items() if heading.startswith("Name"))
    assert name.split("\n") == ["Greta Verdi", "Guest"]


def test_the_list_has_the_names_of_the_guests(office, event):
    EventRegistrationFactory(event=event, guests=2, guest_names="Ada Blu\r\n<b>Ugo</b> Neri")

    [row] = rows(office)

    people = next(text for heading, text in row.items() if heading.startswith("People"))
    assert people.split("\n") == ["3", "Ada Blu", "<b>Ugo</b> Neri"]


def test_the_list_names_a_member_as_the_file_of_the_people_does(office, event):
    member = ClubUserFactory(first_name="Mario", last_name="Rossi", display_name="Falco")
    EventRegistrationFactory(event=event, user=member)

    assert "Mario Rossi (Falco)" in office.get(reverse(LIST)).text


def test_the_list_asks_the_same_questions_for_many(office, event, django_assert_max_num_queries):
    EventRegistrationFactory(event=event)
    office.get(reverse(LIST))
    with django_assert_max_num_queries(100) as one:
        office.get(reverse(LIST))
    EventRegistrationFactory.create_batch(6, event=event)

    with django_assert_max_num_queries(len(one)):
        office.get(reverse(LIST))


# ---------------------------------------------------------------------------
# Members with the same name, in the chooser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["user", "passenger_member"])
def test_two_members_with_the_same_name_can_be_told_apart(office, name):
    same = {"first_name": "Mario", "last_name": "Rossi"}
    first = ClubUserFactory(card_number="C-1", **same)
    second = ClubUserFactory(card_number="C-2", **same)
    without = ClubUserFactory(**same)
    type(without).objects.filter(pk=without.pk).update(
        date_joined=datetime(2027, 1, 2, 12, tzinfo=UTC)
    )

    page = soup(office.get(reverse("eventregistrations:add")))

    shown = {each["value"]: each.text for each in page.select(f"#id_{name} option")}
    assert shown[str(first.pk)] == "Mario Rossi (C-1)"
    assert shown[str(second.pk)] == "Mario Rossi (C-2)"
    assert shown[str(without.pk)] == "Mario Rossi (no card, registered on 2 Jan 2027)"
    text = page.select_one(f"#id_{name}").text
    assert first.email not in text
    assert first.username not in text
