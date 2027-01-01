"""The box "Allow guest registration" of an event."""

import time
from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.events.guests import guest_url
from apps.events.models import EventRegistration
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    translate,
)

pytestmark = pytest.mark.django_db


def form():
    return {
        "first_name": "Wilhelmina",
        "last_name": "Guestson",
        "email": "w.guestson@example.org",
        "guests": 2,
        "website": "",
        "form_ts": int(time.time()) - 10,
    }


def button(client, event):
    page = BeautifulSoup(client.get(event.url).content, "html.parser")
    return page.select_one(".page-event-detail__register a").get_text(strip=True)


def test_a_guest_registers_if_the_event_is_open_to_guests(client):
    event = EventPageFactory()

    assert button(client, event) == "Register Now"
    assert client.post(event.url + "register/", form()).status_code == 302
    assert EventRegistration.objects.get().user is None


def test_only_who_signs_in_can_register(client):
    event = EventPageFactory(allow_guests=False)
    address = event.url + "register/"

    assert button(client, event) == "Sign in to register"
    for response in (client.get(address), client.post(address, form())):
        assert response.url == f"{reverse('account_login')}?next={address}"
    assert not EventRegistration.objects.exists()
    assert "Only people with an account can register" in client.get(response.url).text


def test_a_member_still_registers_and_brings_others(client):
    event = EventPageFactory(allow_guests=False)
    client.force_login(ClubUserFactory())

    assert button(client, event) == "Register Now"
    assert client.get(event.url + "register/").status_code == 200
    client.post(event.url + "register/", form())
    assert EventRegistration.objects.get().guests == 2


def test_the_original_decides_for_every_language(client):
    event = EventPageFactory(allow_guests=False)
    italian = translate(event, "it")
    type(event).objects.filter(pk=italian.pk).update(allow_guests=True)

    assert "login" in client.get(italian.url + "register/").url


def test_who_is_already_registered_keeps_the_page(client):
    event = EventPageFactory(allow_guests=False)
    registration = EventRegistrationFactory(event=event, user=None)

    assert client.get(guest_url(registration)).status_code == 200


# ---------------------------------------------------------------------------
# The value that was stored before the box counted
# ---------------------------------------------------------------------------


def test_the_update_leaves_the_choice_of_the_editor_as_it_is():
    """The box counts at once: nothing in the migration opens an event to guests again."""
    migration = import_module("apps.website.migrations.0071_guest_registrations").Migration
    assert {type(operation).__name__ for operation in migration.operations} == {"AlterField"}


def test_the_box_counts_also_without_a_new_publication(client):
    event = EventPageFactory()
    event.save_revision().publish()
    type(event).objects.filter(pk=event.pk).update(allow_guests=False)

    response = client.get(event.url + "register/")

    assert response.status_code == 302
    assert "login" in response.url
