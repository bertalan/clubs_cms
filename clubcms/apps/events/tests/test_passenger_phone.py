"""The contacts of a passenger are checked, and without a passenger nothing about one is."""

import time

import pytest
from bs4 import BeautifulSoup
from django.forms import model_to_dict
from django.urls import reverse

from apps.events.models import EventRegistration
from apps.factories import EventPageFactory, EventRegistrationFactory

pytestmark = pytest.mark.django_db


def register(client, **passenger):
    data = {
        "first_name": "Ada",
        "last_name": "Rossi",
        "email": "ada@example.org",
        "accept_terms": "on",
        "guests": 0,
        "form_ts": int(time.time()) - 10,
        "passenger_first_name": "Luca",
        "passenger_last_name": "Bianchi",
        **passenger,
    }
    return client.post(EventPageFactory().url + "register/", data)


def test_what_is_not_a_number_is_refused(client):
    response = register(client, has_passenger="on", passenger_phone="ask me")

    page = BeautifulSoup(response.content, "html.parser")
    assert page.select_one("#id_passenger_phone")["aria-invalid"] == "true"
    error = page.select_one("#id_passenger_phone_error").get_text(strip=True)
    assert error == "Write a phone number, for example +39 333 1234567."
    assert page.select_one(".form-errors-box a[href='#id_passenger_phone']")
    assert not EventRegistration.objects.exists()


@pytest.mark.parametrize("phone", ["", "+39 340 7654321", "035/123456 int. 12"])
def test_a_number_or_nothing_is_accepted(client, phone):
    assert register(client, has_passenger="on", passenger_phone=phone).status_code == 302
    assert EventRegistration.objects.get().passenger_phone == phone


def test_what_is_not_an_email_address_is_refused(client):
    response = register(client, has_passenger="on", passenger_email="luca at example")

    page = BeautifulSoup(response.content, "html.parser")
    field = page.select_one("#id_passenger_email")
    assert (field["type"], field["aria-invalid"]) == ("email", "true")
    error = page.select_one("#id_passenger_email_error").get_text(strip=True)
    assert error == "Enter a valid email address."
    assert page.select_one(".form-errors-box a[href='#id_passenger_email']")
    assert not EventRegistration.objects.exists()


@pytest.mark.parametrize("email", ["", "luca@example.org", " luca@example.org "])
def test_an_email_address_or_nothing_is_accepted(client, email):
    assert register(client, has_passenger="on", passenger_email=email).status_code == 302
    assert EventRegistration.objects.get().passenger_email == email.strip()


def save_in_the_admin(admin_client, registration, **changes):
    data = {
        name: value
        for name, value in model_to_dict(registration).items()
        if value is not None and value is not False
    }
    url = reverse("eventregistrations:edit", args=[registration.pk])
    return admin_client.post(url, data | changes)


@pytest.fixture(params=["email", "passenger_email"])
def address(request):
    """The field of the guest and the one of the passenger."""
    return request.param


def test_the_staff_cannot_write_it_wrong_either(admin_client, settings, address):
    settings.STAFF_TWO_STEP = "optional"
    registration = EventRegistrationFactory(has_passenger=True, user=None, first_name="Ada")

    refused = save_in_the_admin(admin_client, registration, **{address: "luca at example"})

    assert refused.status_code == 200
    assert "Enter a valid email address." in refused.text
    registration.refresh_from_db()
    assert getattr(registration, address) == ""
    saved = save_in_the_admin(admin_client, registration, **{address: "luca@example.org"})
    assert saved.status_code == 302
    registration.refresh_from_db()
    assert getattr(registration, address) == "luca@example.org"


def test_an_address_written_wrong_in_the_past_does_not_stop_the_staff(
    admin_client, settings, address
):
    settings.STAFF_TWO_STEP = "optional"
    registration = EventRegistrationFactory(has_passenger=True, **{address: "luca at example"})

    assert save_in_the_admin(admin_client, registration, notes="Comes late").status_code == 302

    registration.refresh_from_db()
    assert (registration.notes, getattr(registration, address)) == (
        "Comes late",
        "luca at example",
    )


@pytest.mark.parametrize(
    "hidden",
    [
        {"passenger_email": "luca at example"},
        {"passenger_phone": "ask me"},
        {"passenger_phone": "+39 340 7654321 " * 3},
        {"passenger_email": f"{'x' * 250}@example.org"},
    ],
)
def test_without_a_passenger_the_hidden_fields_stop_nobody(client, hidden):
    assert register(client, **hidden).status_code == 302
    registration = EventRegistration.objects.get()
    assert registration.passenger_first_name == registration.passenger_email == ""
