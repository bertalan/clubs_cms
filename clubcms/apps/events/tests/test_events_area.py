"""The member's page of registrations: where it is, in which language, what it shows."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup
from django.contrib.messages import get_messages
from django.template import Context, Template
from django.utils import timezone, translation
from wagtail.models import Page

from apps.events.models import EventRegistration
from apps.events.utils import events_area_url, promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    EventsAreaPageFactory,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.website.models.pages import EventsAreaPage

pytestmark = pytest.mark.django_db

IBAN = "IT60X0542811101000000123456"


@pytest.fixture
def member(client):
    member = ClubUserFactory()
    client.force_login(member)
    return member


def register(client, event, **data):
    return client.post(event.url + "register/", {"accept_terms": "on", "guests": 0, **data})


def soup(response):
    return BeautifulSoup(response.content, "html.parser")


def text_of(element):
    return " ".join(element.get_text(" ").split())


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


# ---------------------------------------------------------------------------
# The language of the page
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("linked", [True, False], ids=["translated", "added by hand"])
@pytest.mark.parametrize("first", ["en", "it"])
def test_the_address_is_the_one_of_the_active_language(first, linked):
    home = Page.objects.get(depth=2)
    italian_home = translate(home, "it")
    parents = {"en": home, "it": italian_home}
    second = "it" if first == "en" else "en"
    pages = {first: EventsAreaPageFactory(parent=parents[first], slug=f"area-{first}")}
    if linked:
        pages[second] = translate(pages[first], second)
    else:
        pages[second] = EventsAreaPageFactory(parent=parents[second], slug=f"area-{second}")

    for language, page in pages.items():
        with translation.override(language):
            address = events_area_url("my_registrations")
            in_template = Template(
                "{% load website_tags %}{% events_area_url 'my_registrations' %}"
            ).render(Context())
        assert address == in_template == f"{page.url}my-registrations/"
        assert address.startswith(f"/{language}/")


def test_without_a_version_in_this_language_there_is_the_other_one():
    page = EventsAreaPageFactory()

    with translation.override("de"):
        assert events_area_url("my_registrations") == f"{page.url}my-registrations/"


def test_an_italian_member_stays_in_italian(client, member):
    EventsAreaPageFactory()
    event = EventPageFactory(base_fee=50)
    italian = translate(event, "it")
    translate(EventsAreaPage.objects.get(), "it")

    response = register(client, italian)

    registration = EventRegistration.objects.get(user=member)
    assert re.fullmatch(rf"/it/.+/payment/{registration.pk}/", response.url)


def test_the_pages_name_the_event_in_the_language_of_the_reader(client, member, payment_settings):
    """The registration keeps the version of the event where the member registered."""
    area = translate(EventsAreaPageFactory(), "it")
    event = EventPageFactory(title="Winter ride", base_fee=50)
    italian = translate(event, "it")
    italian.title = "Giro invernale"
    italian.save_revision().publish()
    registration = EventRegistrationFactory(event=event, user=member, payment_amount=50)

    row = soup(client.get(f"{area.url}my-registrations/")).main.table
    payment = soup(client.get(f"{area.url}payment/{registration.pk}/")).main

    assert row.select_one(f'a[href="{italian.url}"]').get_text(strip=True) == "Giro invernale"
    assert "Giro invernale" in payment.get_text()
    assert "Winter ride" not in row.get_text() + payment.get_text()


def test_the_notice_of_a_free_place_is_in_the_language_of_who_receives_it(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "it"
    area = EventsAreaPageFactory()
    italian = translate(area, "it")
    event = EventPageFactory(max_attendees=1)
    EventRegistrationFactory(event=event, status="waitlist")
    NotificationQueue.objects.all().delete()

    with translation.override("en"):  # the language of who gave the place back
        promote_from_waitlist(event)

    urls = set(NotificationQueue.objects.values_list("url", flat=True))
    assert urls == {f"{italian.url}my-registrations/"}


# ---------------------------------------------------------------------------
# What a member sees after registering
# ---------------------------------------------------------------------------


def test_after_a_free_registration(client, member):
    EventsAreaPageFactory()
    event = EventPageFactory(title="Winter ride")

    response = register(client, event)

    assert response.url == events_area_url("my_registrations")
    page = soup(client.get(response.url)).main
    assert "You are registered for Winter ride" in text_of(page.select_one(".messages-container"))
    assert "Winter ride" in text_of(page.table)


def test_after_a_registration_to_pay(client, member, payment_settings):
    EventsAreaPageFactory()
    event = EventPageFactory(title="Winter ride", base_fee=288)

    response = register(client, event)

    registration = EventRegistration.objects.get(user=member)
    assert response.url == events_area_url("payment_choice", args=[registration.pk])
    page = soup(client.get(response.url)).main
    assert "You are registered for Winter ride" in text_of(page.select_one(".messages-container"))
    assert "288.00 €" in text_of(page)
    assert page.select_one("button[name=provider][value=bank_transfer]")

    row = soup(client.get(events_area_url("my_registrations"))).main.select_one("tbody tr")
    assert "288.00 €" in text_of(row)
    assert row.select_one("a.btn--primary")["href"] == response.url


@pytest.mark.parametrize("fee", [0, 50])
def test_without_the_page_the_member_reads_what_to_do(client, member, fee):
    event = EventPageFactory(title="Winter ride", base_fee=fee)

    response = register(client, event)

    assert response.url == event.url
    [message] = messages_of(response)
    assert "You are registered" in message
    assert ("50.00 €" in message and "write to the club" in message) == bool(fee)


def test_without_the_page_nothing_links_to_it(client, member):
    event = EventPageFactory()
    EventRegistrationFactory(event=event, user=member)

    page = soup(client.get(event.url))

    assert "You are registered" in page.main.get_text()
    assert not [a for a in page.select("a") if a.get_text(strip=True).startswith("My registrations")]
    assert not [a for a in page.select("a") if a.get_text(strip=True) == "My events"]
    assert not page.select('a[href="#"]')


def test_the_menu_leads_to_the_page(client, member):
    area = EventsAreaPageFactory()

    page = soup(client.get(EventPageFactory().url))

    [link] = [a for a in page.select("nav a") if a.get_text(strip=True) == "My events"]
    assert link["href"] == f"{area.url}my-registrations/"


def test_without_the_page_the_notice_of_a_free_place_opens_the_event():
    event = EventPageFactory(max_attendees=1)
    EventRegistrationFactory(event=event, status="waitlist")
    NotificationQueue.objects.all().delete()

    promote_from_waitlist(event)

    assert set(NotificationQueue.objects.values_list("url", flat=True)) == {event.url}


# ---------------------------------------------------------------------------
# The list on a phone
# ---------------------------------------------------------------------------


def test_every_value_of_the_list_has_its_name(client, member):
    """On a phone each row is a card, without the header of the table."""
    EventsAreaPageFactory()
    EventRegistrationFactory(user=member, payment_amount=50)

    table = soup(client.get(events_area_url("my_registrations"))).main.table

    names = [cell.get_text(strip=True) for cell in table.select("thead th")]
    assert [cell["data-label"] for cell in table.select("tbody td")] == names
    # A table that the style shows in blocks is still a table for screen readers.
    assert table["role"] == "table"
    assert {row["role"] for row in table.select("tr")} == {"row"}
    assert {cell["role"] for cell in table.select("td")} == {"cell"}


# ---------------------------------------------------------------------------
# The bank transfer
# ---------------------------------------------------------------------------


def test_the_iban_is_in_groups_and_can_be_copied(client, member, payment_settings):
    EventsAreaPageFactory()
    registration = EventRegistrationFactory(
        user=member,
        payment_amount=Decimal("99.00"),
        payment_provider="bank_transfer",
        payment_reference="EVT-00068-3FDB",
        payment_expires_at=timezone.now() + timedelta(days=5),
    )

    page = soup(
        client.get(events_area_url("bank_transfer_instructions", args=[registration.pk]))
    ).main

    assert text_of(page.select_one(".page-payment__iban")) == "IT60 X054 2811 1010 0000 0123 456"
    buttons = page.select("button[data-copy]")
    assert [button["data-copy"] for button in buttons] == [IBAN, "EVT-00068-3FDB"]
    for button in buttons:
        assert button.has_attr("hidden")  # until the script knows that it can copy
        assert page.find(id=button["data-status"])["role"] == "status"
        assert button["data-done"] and button["data-failed"]
    assert "copy-button.js" in str(page.parent)


@pytest.mark.parametrize("stored", [IBAN, "it60 x054 2811 1010 0000 0123 456", ""])
def test_the_groups_do_not_depend_on_how_staff_wrote_the_iban(stored):
    written = Template("{% load website_tags %}{{ iban|in_fours }}").render(Context({"iban": stored}))

    assert written.upper() == ("IT60 X054 2811 1010 0000 0123 456" if stored else "")
