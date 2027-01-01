"""The registration form never lists or links other users as passengers."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.events.admin import event_registration_viewset
from apps.events.models import EventRegistration
from apps.factories import ClubUserFactory
from apps.website.models import EventDetailPage

pytestmark = pytest.mark.django_db

OTHER = {
    "username": "hidden_username",
    "email": "hidden_mail@example.org",
    "first_name": "Hiddenfirst",
    "last_name": "Hiddenlast",
    "display_name": "Hiddennick",
}


@pytest.fixture()
def event():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(
        instance=EventDetailPage(
            title="Rally",
            slug="rally",
            start_date=timezone.now() + timedelta(days=30),
            registration_open=True,
        )
    )


@pytest.fixture()
def register_url(event):
    return event.url + "register/"


@pytest.fixture()
def other():
    return ClubUserFactory(card_number="CARD-HIDDEN", **OTHER)


def post_data(**extra):
    return {"accept_terms": "on", "guests": 0, "has_passenger": "on", **extra}


def test_page_does_not_name_other_users(client, register_url, active_member, other):
    client.force_login(active_member)

    for response in (client.get(register_url), client.post(register_url, post_data())):
        assert response.status_code == 200
        html = response.content.decode()
        assert "passenger_first_name" in html
        assert [v for v in (*OTHER.values(), "Hiddenf", "CARD-HIDDEN") if v in html] == []


def test_posted_user_id_is_not_linked(client, event, register_url, active_member, other):
    client.force_login(active_member)

    client.post(
        register_url,
        post_data(
            passenger_is_member="on",
            passenger_member=other.pk,
            passenger_first_name="Anna",
            passenger_last_name="Verdi",
        ),
    )

    registration = EventRegistration.objects.get(event=event, user=active_member)
    assert registration.has_passenger
    assert registration.passenger_first_name == "Anna"
    assert registration.passenger_member is None
    assert not registration.passenger_is_member


def test_posted_user_id_does_not_replace_the_name(client, event, register_url, active_member, other):
    client.force_login(active_member)

    response = client.post(
        register_url, post_data(passenger_is_member="on", passenger_member=other.pk)
    )

    assert "passenger_first_name" in response.context["form"].errors
    assert not EventRegistration.objects.filter(event=event).exists()


@pytest.mark.parametrize("signed_in", [True, False])
def test_the_page_asks_only_what_is_needed(client, register_url, active_member, signed_in):
    if signed_in:
        client.force_login(active_member)

    html = client.get(register_url).content.decode()

    for name in ("first_name", "last_name", "phone", "email", "emergency_contact"):
        assert f'name="passenger_{name}"' in html
    assert "fiscal" not in html.lower()
    assert "birth" not in html.lower()


def test_the_notes_ask_not_to_write_health_data(client, register_url, active_member):
    client.force_login(active_member)

    html = client.get(register_url).content.decode()

    notes = re.search(r'<textarea[^>]*name="notes"[^>]*>', html)[0]
    help_id = re.search(r'aria-describedby="([^" ]+)', notes)[1]
    text = re.search(rf'<div[^>]*id="{help_id}"[^>]*>(.*?)</div>', html, re.S)[1]
    assert text.strip() == (
        "If you have a food intolerance, write only that there is one. "
        "Tell the organisers the details in person."
    )
    assert "placeholder" not in notes


def test_an_error_is_tied_to_its_field(client, register_url, active_member):
    client.force_login(active_member)

    html = client.post(register_url, post_data()).content.decode()

    tag = re.search(r'<input[^>]*name="passenger_first_name"[^>]*>', html)[0]
    assert 'aria-invalid="true"' in tag
    ids = re.search(r'aria-describedby="([^"]+)"', tag)[1].split()
    assert "id_passenger_first_name_error" in ids
    assert all(html.count(f'id="{name}"') == 1 for name in ids)


def test_saved_registration_keeps_its_passenger(client, event, active_member, other):
    """Registrations are edited only in the admin."""
    registration = EventRegistration.objects.create(
        event=event,
        user=active_member,
        has_passenger=True,
        passenger_is_member=True,
        passenger_member=other,
    )
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    url = reverse(
        event_registration_viewset.get_url_name("edit"), args=[registration.pk]
    )

    form = client.get(url).context["form"]
    values = {field.html_name: field.value() for field in form}
    # A browser does not send empty choices and unchecked boxes.
    data = {k: v for k, v in values.items() if v is not None and v is not False}
    response = client.post(url, {**data, "notes": "Changed"})

    assert response.status_code == 302, response.context["form"].errors
    registration.refresh_from_db()
    assert registration.notes == "Changed"
    assert registration.passenger_is_member
    assert registration.passenger_member == other
