"""The phone of a passenger is checked like the other phone numbers."""

import time

import pytest
from bs4 import BeautifulSoup

from apps.events.models import EventRegistration
from apps.factories import EventPageFactory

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


def test_without_a_passenger_the_hidden_field_stops_nobody(client):
    assert register(client, passenger_phone="ask me").status_code == 302
