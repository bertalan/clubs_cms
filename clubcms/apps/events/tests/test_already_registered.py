"""Who is registered already reads it before the form, and who cancels reads that it is done."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone

from apps.events.models import EventFavorite, EventRegistration
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    EventsAreaPageFactory,
    PageFactory,
    SaleConditionsPageFactory,
    translate,
)
from apps.website.models.pages import EventsPage

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def area(db):
    return EventsAreaPageFactory()


@pytest.fixture()
def member(client):
    member = ClubUserFactory()
    client.force_login(member)
    return member


def card_of(response, selector):
    return BeautifulSoup(response.content, "html.parser").select_one(selector)


def favourite_card(client):
    return card_of(client.get(events_area_url("my_events")), ".page-my-events__card")


@pytest.mark.parametrize(
    "status, words",
    [
        ("registered", "You are registered"),
        ("confirmed", "You are registered"),
        ("waitlist", "You are on the waiting list"),
        ("cancelled", None),
        (None, None),
    ],
)
def test_the_favourites_say_it(client, member, status, words):
    event = EventPageFactory()
    EventFavorite.objects.create(user=member, event=event)
    EventRegistrationFactory(event=event)  # somebody else
    if status:
        EventRegistrationFactory(event=event, user=member, status=status)

    card = favourite_card(client)

    assert bool(card.select_one(f'a[href="{event.url}register/"]')) == (words is None)
    link = card.select_one(f'.page-my-events__card-actions a[href="{events_area_url("my_registrations")}"]')
    assert (" ".join(link.get_text().split()) if link else None) == words


def test_the_favourites_say_it_when_the_event_is_full(client, member):
    event = EventPageFactory(max_attendees=1)
    EventFavorite.objects.create(user=member, event=event)
    EventRegistrationFactory(event=event, user=member)

    assert "You are registered" in favourite_card(client).text


def test_the_favourites_know_the_other_languages(client, member):
    event = EventPageFactory()
    EventFavorite.objects.create(user=member, event=event)
    EventRegistrationFactory(event=translate(event, "it"), user=member)

    assert "You are registered" in favourite_card(client).text


def test_the_list_of_the_events_says_it(client, member):
    class EventsPageFactory(PageFactory):
        class Meta:
            model = EventsPage

        title = "Events"
        slug = "events"

    events = EventsPageFactory()
    mine, other = (EventPageFactory(title=title, parent=events) for title in ("Mine", "Other"))
    EventRegistrationFactory(event=mine, user=member)

    page = BeautifulSoup(client.get(events.url).content, "html.parser")

    offers = {
        card.select_one(".event-card__title").get_text(strip=True): " ".join(
            card.select_one(".event-card__cta").get_text().split()
        )
        for card in page.select(".event-card")
    }
    assert offers == {"Mine": "You are registered", "Other": "Register"}


@pytest.mark.parametrize(
    "status, words",
    [
        ("registered", "You are already registered for this event."),
        ("waitlist", "You are on the waiting list"),
    ],
)
def test_the_form_does_not_open_twice(client, member, status, words):
    event = EventPageFactory(max_attendees=3)
    EventRegistrationFactory(event=event, user=member, status=status)

    response = client.get(event.url + "register/", follow=True)

    assert response.redirect_chain == [(events_area_url("my_registrations"), 302)]
    assert words in card_of(response, ".messages-container").text


def test_without_a_page_of_registrations_the_event_opens(client, member, area):
    area.delete()
    event = EventPageFactory()
    EventRegistrationFactory(event=event, user=member)

    response = client.get(event.url + "register/", follow=True)

    assert response.redirect_chain == [(event.url, 302)]
    assert "You are already registered for this event." in response.text


def test_who_has_cancelled_can_register_again(client, member):
    event = EventPageFactory()
    EventRegistrationFactory(event=event, user=member, status="cancelled")

    assert client.get(event.url + "register/").status_code == 200


# ---------------------------------------------------------------------------
# The member who cancels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount, status", [(0, "paid"), (50, "pending")])
def test_who_cancels_without_having_paid_reads_that_it_is_done(client, member, amount, status):
    registration = EventRegistrationFactory(
        user=member, payment_amount=amount, payment_status=status, payment_provider="free"
    )

    page = client.post(events_area_url("cancel", args=[registration.pk]), follow=True)

    words = card_of(page, ".messages-container").text
    assert "Your registration is cancelled." in words
    assert "paid" not in words


def test_nothing_is_said_when_nothing_was_cancelled(client, member):
    event = EventPageFactory(
        start_date=timezone.now() - timedelta(hours=1), end_date=timezone.now() + timedelta(days=1)
    )
    registration = EventRegistrationFactory(event=event, user=member)

    page = client.post(events_area_url("cancel", args=[registration.pk]), follow=True)

    assert EventRegistration.objects.get().status == "registered"
    assert "Your registration is cancelled." not in page.text


# ---------------------------------------------------------------------------
# The price of who pays nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("discount, pays", [(100, False), (50, True)])
def test_who_pays_nothing_does_not_read_paid_event(client, active_member, discount, pays):
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=50, member_discount_percent=discount)
    client.force_login(active_member)

    price = card_of(client.get(event.url), ".page-event-detail__price").parent
    form_price = card_of(client.get(event.url + "register/"), ".register-pricing__row--total")

    assert ("Paid event" in price.text) == pays
    assert ("Paid event" in form_price.text) == pays
