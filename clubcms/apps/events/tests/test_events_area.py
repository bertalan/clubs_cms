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

from apps.events.forms import EventRegistrationForm
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import start_bank_transfer
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.utils import events_area_url, promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    EventsAreaPageFactory,
    accepted_conditions,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.website.models.pages import EventsAreaPage, EventsPage

pytestmark = pytest.mark.django_db

IBAN = "IT60X0542811101000000123456"


@pytest.fixture
def member(client):
    member = ClubUserFactory()
    client.force_login(member)
    return member


def register(client, event, **data):
    return client.post(event.url + "register/", {**accepted_conditions(), "guests": 0, **data})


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


@pytest.mark.parametrize(
    "fee, title, says",
    [
        (50, "Registration received: Winter ride", "confirms it when the payment arrives"),
        (0, "Registration confirmed: Winter ride", "You are registered for Winter ride"),
    ],
    ids=["to pay", "free"],
)
def test_the_notice_confirms_nothing_before_the_payment(client, member, fee, title, says):
    event = EventPageFactory(title="Winter ride", base_fee=fee)

    register(client, event)

    notice = NotificationQueue.objects.get(recipient=member)
    assert notice.title == title
    assert says in notice.body
    assert "Winter ride" in notice.body
    assert ("payment" in notice.body) == bool(fee)


@pytest.mark.parametrize("language", ["en", "it"])
def test_an_empty_list_leads_to_the_events_of_the_same_language(client, member, language):
    """The two pages have nothing in common, like the ones that code makes."""
    home = Page.objects.get(depth=2)
    parents = {"en": home, "it": translate(home, "it")}
    events = {
        code: parents[code].add_child(instance=EventsPage(title=name, slug=f"events-{code}"))
        for code, name in [("it", "I nostri eventi"), ("en", "Our events")]
    }
    area = EventsAreaPageFactory(parent=parents[language])

    page = soup(client.get(f"{area.url}my-registrations/")).main

    [link] = page.select(".page-registrations__empty a")
    assert link["href"] == events[language].url


def test_without_events_the_empty_list_offers_nothing(client, member):
    area = EventsAreaPageFactory()

    page = soup(client.get(f"{area.url}my-registrations/")).main

    assert "You have not registered for any events yet." in page.get_text()
    assert "Browse Events" not in page.get_text()


# ---------------------------------------------------------------------------
# Too late for a bank transfer
# ---------------------------------------------------------------------------

TOO_LATE = "It is too late for a bank transfer"


def to_pay(member, starts_in, **data):
    event = EventPageFactory(base_fee=50, start_date=timezone.now() + starts_in)
    return EventRegistrationFactory(event=event, user=member, payment_amount=50, **data)


def choice(client, registration):
    """The address of the page where the member chooses, and what is on it."""
    address = events_area_url("payment_choice", args=[registration.pk])
    return address, soup(client.get(address)).main


def ways(page):
    return [button["value"] for button in page.select("button[name=provider]")]


@pytest.fixture
def only_transfers(payment_settings):
    payment_settings.stripe_test_enabled = payment_settings.paypal_test_enabled = False
    payment_settings.save()
    return payment_settings


@pytest.mark.parametrize("starts_in", [timedelta(hours=23), timedelta(days=-2)])
def test_a_late_transfer_is_not_offered(client, member, only_transfers, starts_in):
    EventsAreaPageFactory()
    contact = ContactPageFactory()

    _address, page = choice(client, to_pay(member, starts_in))

    assert ways(page) == []
    assert TOO_LATE in text_of(page)
    assert "To pay, write to the club" in text_of(page)
    assert "Try again later" not in text_of(page)
    assert page.select_one(f'a[href="{contact.url}"]')


def test_the_other_ways_to_pay_stay(client, member, payment_settings):
    EventsAreaPageFactory()

    _address, page = choice(client, to_pay(member, timedelta(hours=23)))

    assert ways(page) == ["stripe", "paypal"]
    assert TOO_LATE in text_of(page)
    assert "Or write to the club." in text_of(page)


@pytest.mark.parametrize("provider", ["stripe", "paypal"])
@pytest.mark.parametrize("starts_in", [timedelta(days=30), timedelta(days=-2)])
def test_nobody_opens_a_payment_for_an_event_that_is_offline_or_over(
    client, member, payment_settings, stripe_session, paypal, starts_in, provider
):
    EventsAreaPageFactory()
    registration = to_pay(member, starts_in)
    if starts_in > timedelta(0):
        registration.event.unpublish()

    address, page = choice(client, registration)
    response = client.post(address, {"provider": provider})

    assert ways(page) == ways(soup(response).main) == []
    assert "write to the club" in text_of(page)
    stripe_session.create.assert_not_called()
    assert paypal.orders == []


def test_a_transfer_that_has_started_goes_on_after_the_event(client, member, payment_settings):
    """The person still finds the account and the reference."""
    EventsAreaPageFactory()
    registration = to_pay(member, timedelta(days=-2), payment_reference="EVT-1-1-R")

    _address, page = choice(client, registration)

    assert ways(page) == ["bank_transfer"]


def test_the_server_refuses_a_late_transfer(client, member, only_transfers):
    """The page was open since the day before."""
    EventsAreaPageFactory()
    registration = to_pay(member, timedelta(hours=23))
    address, _page = choice(client, registration)
    NotificationQueue.objects.all().delete()

    response = client.post(address, {"provider": "bank_transfer"})

    assert response.status_code == 200
    assert TOO_LATE in text_of(soup(response).main)
    registration.refresh_from_db()
    assert registration.payment_provider == registration.payment_reference == ""
    assert registration.payment_expires_at is None
    assert not NotificationQueue.objects.exists()
    assert expire_pending_bank_transfers() == 0


def test_nothing_starts_a_late_transfer(member, payment_settings):
    late, in_time = to_pay(member, timedelta(hours=23)), to_pay(member, timedelta(hours=25))

    assert not start_bank_transfer(late, payment_settings)
    assert start_bank_transfer(in_time, payment_settings)

    late.refresh_from_db()
    in_time.refresh_from_db()
    assert late.payment_expires_at is None
    assert in_time.payment_expires_at > timezone.now()


@pytest.mark.parametrize("provider", ["bank_transfer", "stripe"])
@pytest.mark.parametrize("status", ["pending", "expired"])
def test_a_transfer_chosen_before_stays_as_it_was(
    client, member, only_transfers, status, provider
):
    """The money may be on its way: the member still finds the account and the reference."""
    EventsAreaPageFactory()
    deadline = timezone.now() - timedelta(hours=1)
    registration = to_pay(
        member,
        timedelta(hours=23),
        payment_provider=provider,
        payment_reference="EVT-1",
        payment_expires_at=deadline,
        payment_status=status,
    )

    address, page = choice(client, registration)
    client.post(address, {"provider": "bank_transfer"})

    # The deadline is over, so nothing starts here any more.
    assert ways(page) == []
    assert TOO_LATE not in text_of(page)
    details = events_area_url("bank_transfer_instructions", args=[registration.pk])
    assert page.find("a", string="See the details of the bank transfer")["href"] == details
    assert "EVT-1" in client.get(details).text
    registration.refresh_from_db()
    assert registration.payment_expires_at == deadline
    assert registration.payment_reference == "EVT-1"
    assert registration.payment_status == status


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
# What is to pay, and what happens to the money
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields, shown",
    [
        ({"status": "registered"}, "Pending 50.00 €"),
        ({"status": "registered", "payment_status": "expired"}, "Expired 50.00 €"),
        ({"status": "waitlist"}, "50.00 € only if a place becomes free"),
        ({"status": "cancelled"}, "Nothing to pay"),
        ({"status": "cancelled", "payment_status": "expired"}, "Nothing to pay"),
        ({"status": "waitlist", "payment_status": "paid"}, "Paid 50.00 €"),
        ({"status": "cancelled", "payment_status": "refunded"}, "Refunded 50.00 €"),
    ],
)
def test_the_list_asks_for_money_only_who_has_to_pay(client, member, fields, shown):
    """Who waits for a place read "Pending 50.00 €", with nothing to pay."""
    EventsAreaPageFactory()
    EventRegistrationFactory(user=member, payment_amount=50, **fields)

    page = soup(client.get(events_area_url("my_registrations")))

    assert text_of(page.select_one(".page-registrations__cell--payment")) == shown


PAID = "You have already paid. The club decides if it gives the money back."
LEFT = "If your bank transfer has already left, write to the club about the money."
DOUBT = "A payment of yours is still to be checked. The club decides about that money."


@pytest.mark.parametrize(
    "fields, doubt, said",
    [
        ({"payment_amount": 0, "payment_status": "paid"}, None, None),
        ({"payment_provider": "stripe"}, None, None),
        ({"payment_status": "paid"}, None, PAID),
        ({"payment_status": "paid", "status": "waitlist"}, None, PAID),
        ({"payment_status": "refunded"}, None, None),
        ({"payment_provider": "bank_transfer"}, None, LEFT),
        ({"payment_provider": "stripe", "payment_reference": "EVT-1"}, None, LEFT),
        ({"payment_reference": "EVT-1", "payment_status": "expired"}, None, LEFT),
        ({"payment_provider": "paypal"}, "unverified", DOUBT),
        ({"payment_provider": "paypal"}, "too_little", DOUBT),
    ],
)
def test_the_question_says_what_happens_to_the_money(client, member, fields, doubt, said):
    EventsAreaPageFactory()
    values = {"payment_amount": 50, **fields}
    registration = EventRegistrationFactory(user=member, **values)
    if doubt:
        LatePayment.objects.create(
            provider="paypal", amount=50, registration=registration, reason=doubt
        )

    page = soup(client.get(events_area_url("my_registrations")))

    question = page.select_one(".page-registrations__cancel-form button")["onclick"]
    assert "Are you sure you want to cancel this registration?" in question
    for sentence in (PAID, LEFT, DOUBT):
        assert (sentence in question) == (sentence == said)


@pytest.mark.parametrize("starts_in, offered", [(1, True), (-1, False)])
def test_nobody_cancels_when_the_event_has_started(client, member, starts_in, offered):
    """The button did nothing: the site refuses, and did not say so."""
    EventsAreaPageFactory()
    event = EventPageFactory(
        start_date=timezone.now() + timedelta(hours=starts_in),
        end_date=timezone.now() + timedelta(days=2),
    )
    EventRegistrationFactory(user=member, event=event)

    page = soup(client.get(events_area_url("my_registrations")))

    assert bool(page.select_one(".page-registrations__cancel-form")) == offered


def test_the_help_of_a_field_needs_no_line_breaks():
    """On the page they are spaces: two guests seemed to be one person."""
    for name, field in EventRegistrationForm.base_fields.items():
        assert "\n" not in str(field.help_text), name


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
        # Without one of our kinds of button it has no border in the dark, and reads as plain text.
        assert "btn--secondary" in button["class"]
    assert "copy-button.js" in str(page.parent)


@pytest.mark.parametrize("stored", [IBAN, "it60 x054 2811 1010 0000 0123 456", ""])
def test_the_groups_do_not_depend_on_how_staff_wrote_the_iban(stored):
    written = Template("{% load website_tags %}{{ iban|in_fours }}").render(Context({"iban": stored}))

    assert written.upper() == ("IT60 X054 2811 1010 0000 0123 456" if stored else "")
