"""The box "Allow guest registration" of an event."""

import time
from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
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


def migrate():
    migration = import_module("apps.website.migrations.0071_guest_registrations")
    migration.keep_the_events_open_to_guests(apps, None)


def revised(**fields):
    event = EventPageFactory(**fields)
    event.save_revision().publish()
    event.refresh_from_db()
    assert not event.has_unpublished_changes
    return event


def test_no_published_event_closes_by_itself(client):
    event = revised(allow_guests=False)
    made_by_code = EventPageFactory(allow_guests=False)

    migrate()

    for page in (event, made_by_code):
        page.refresh_from_db()
        assert page.allow_guests
        assert client.get(page.url + "register/").status_code == 200
    # The choice of the editor waits for the next publication, and the panel shows it.
    assert event.has_unpublished_changes
    assert not made_by_code.has_unpublished_changes
    event.get_latest_revision().publish()
    event.refresh_from_db()
    assert not event.allow_guests


def test_the_other_events_do_not_change():
    open_event, draft = revised(), EventPageFactory(allow_guests=False, live=False)

    migrate()

    for page, allowed in ((open_event, True), (draft, False)):
        page.refresh_from_db()
        assert page.allow_guests is allowed
        assert not page.has_unpublished_changes


def test_the_box_of_the_original_counts_also_when_only_a_translation_is_online(client):
    original = revised(allow_guests=False)
    italian = translate(original, "it")
    original.unpublish()

    migrate()

    assert client.get(italian.url + "register/").status_code == 200
    original.refresh_from_db()
    assert original.allow_guests
    assert original.has_unpublished_changes
