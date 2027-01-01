"""
Nobody registers for an event with a price before the club has published its conditions of sale.

Free events, and who has already registered, notice nothing.
"""

import json
import time
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page, PageViewRestriction

from apps.events.models import EventRegistration
from apps.events.utils import events_area_url, promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    SaleConditionsPageFactory,
    translate,
)
from apps.website.models import EventsPage

pytestmark = pytest.mark.django_db

LATER = "They will open later"


@pytest.fixture(params=["member", "guest"])
def reader(request, client):
    if request.param == "member":
        client.force_login(ClubUserFactory())
    return client


def form_data(**data):
    return {
        "first_name": "Wilhelmina",
        "last_name": "Guestson",
        "email": "w.guestson@example.org",
        "guests": 0,
        "website": "",
        "form_ts": int(time.time()) - 10,
        "accept_terms": "on",
        **data,
    }


def soup_of(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def is_open(client, event):
    """What the page of the event, the form and the server say, which must be the same."""
    page = soup_of(client.get(event.url)).main
    form = soup_of(client.get(event.url + "register/")).main
    client.post(event.url + "register/", form_data())
    answers = {
        bool(page.select(f'a[href="{event.url}register/"]')),
        LATER not in page.text,
        bool(form.select("form.register-form")),
        LATER not in form.text,
        EventRegistration.objects.of_event(event).exists(),
    }
    assert len(answers) == 1
    return answers.pop()


@pytest.mark.parametrize("state", ["no page", "draft", "closed"])
@pytest.mark.parametrize("price", [{"base_fee": 50}, {"passenger_fee": 20}], ids=["event", "passenger"])
def test_an_event_with_a_price_opens_later(reader, state, price):
    if state != "no page":
        conditions = SaleConditionsPageFactory(live=state == "closed")
    if state == "closed":
        PageViewRestriction.objects.create(
            page=conditions, restriction_type=PageViewRestriction.PASSWORD, password="ride"
        )

    assert not is_open(reader, EventPageFactory(**price))


@pytest.mark.parametrize(
    "price",
    [{}, {"passenger_fee": 20, "passenger_included": True}],
    ids=["free", "passenger included"],
)
def test_an_event_without_a_price_is_open(reader, price):
    assert is_open(reader, EventPageFactory(**price))


def test_it_opens_with_the_conditions(reader):
    event = EventPageFactory(base_fee=50)
    assert LATER in reader.get(event.url).text

    SaleConditionsPageFactory()

    page = soup_of(reader.get(event.url)).main
    assert LATER not in page.text
    assert page.select(f'a[href="{event.url}register/"]')
    form = soup_of(reader.get(event.url + "register/")).main
    data = form_data(conditions_shown=form.find("input", attrs={"name": "conditions_shown"})["value"])
    reader.post(event.url + "register/", data)
    assert EventRegistration.objects.get().conditions


def test_the_conditions_in_another_language_are_enough(reader):
    """Who registers reads and accepts that text: better than no text at all."""
    conditions = SaleConditionsPageFactory()
    italian = translate(conditions, "it")
    conditions.unpublish()

    form = soup_of(reader.get(EventPageFactory(base_fee=50).url + "register/")).main

    label = form.find("label", attrs={"for": "id_accept_terms"})
    assert [link["href"] for link in label.select("a")] == [italian.url]


def test_a_member_with_the_whole_discount_waits_too(client):
    """The event has a price, whoever asks."""
    client.force_login(ClubUserFactory())
    tomorrow = timezone.now() + timedelta(days=1)
    event = EventPageFactory(base_fee=50, early_bird_discount=100, early_bird_deadline=tomorrow)
    assert not is_open(client, event)


@pytest.mark.parametrize("change", [{"registration_open": False}, {"max_attendees": 1}])
def test_a_closed_event_does_not_promise_to_open(reader, change):
    event = EventPageFactory(base_fee=50, **change)
    EventRegistrationFactory(event=event)

    for address in (event.url, event.url + "register/"):
        assert LATER not in reader.get(address).text
    reader.post(event.url + "register/", form_data())
    assert EventRegistration.objects.count() == 1


def test_who_closes_the_page_while_the_form_is_open(reader):
    conditions = SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=50)
    form = soup_of(reader.get(event.url + "register/")).main
    shown = form.find("input", attrs={"name": "conditions_shown"})["value"]
    conditions.unpublish()

    answer = reader.post(event.url + "register/", form_data(conditions_shown=shown))

    assert LATER in answer.text
    assert not EventRegistration.objects.exists()


def test_the_lists_do_not_invite_to_register(client):
    home = Page.objects.filter(depth=2).first()
    events = home.add_child(instance=EventsPage(title="Events", slug="events"))
    event = EventPageFactory(parent=events, base_fee=50)

    assert "register/" not in str(soup_of(client.get(events.url)).main)
    offer = [
        json.loads(script.string)["offers"]
        for script in soup_of(client.get(event.url)).find_all("script", type="application/ld+json")
        if "offers" in json.loads(script.string)
    ]
    assert [o["availability"] for o in offer] == ["https://schema.org/SoldOut"]

    SaleConditionsPageFactory()
    assert f'href="{event.url}register/"' in client.get(events.url).text


# ---------------------------------------------------------------------------
# Who has already registered
# ---------------------------------------------------------------------------


def test_who_is_registered_can_still_pay(client, events_area_page, payment_settings):
    registration = EventRegistrationFactory(event=EventPageFactory(base_fee=50), payment_amount=50)
    client.force_login(registration.user)
    address = events_area_url("payment_choice", args=[registration.pk])

    assert 'value="stripe"' in client.get(address).text
    client.post(address, {"provider": "bank_transfer"})

    registration.refresh_from_db()
    assert registration.payment_provider == "bank_transfer"
    page = soup_of(client.get(registration.event.url)).main
    assert "You are registered" in page.text
    assert LATER not in page.text


def test_who_waits_still_gets_the_free_place():
    """They have registered before. To keep the place empty would not make them accept anything."""
    event = EventPageFactory(base_fee=50, max_attendees=1)
    waiting = EventRegistrationFactory(event=event, status="waitlist", payment_amount=50)

    assert promote_from_waitlist(event) == [waiting]
