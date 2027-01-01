"""The conditions of sale: who has to accept them, which text, and what stays in the registration."""

import re
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Locale, PageViewRestriction

from apps.core.tests.css_page import Page as StyledPage
from apps.core.tests.test_theme_contrast import every_theme
from apps.events.guests import guest_url
from apps.events.models import AcceptedConditions, EventRegistration
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    PrivacyPageFactory,
    SaleConditionsPageFactory,
    translate,
)

pytestmark = pytest.mark.django_db

TO_PAY = "Register and pay"


@pytest.fixture(params=["member", "guest"])
def reader(request, client):
    if request.param == "member":
        client.force_login(ClubUserFactory())
    return client


@pytest.fixture()
def event():
    return EventPageFactory(base_fee=50)


def soup(response):
    return BeautifulSoup(response.content, "html.parser")


def form_of(response):
    return soup(response).select_one("form.register-form")


def open_form(client, event):
    return form_of(client.get(event.url + "register/"))


def send(client, event, form, **data):
    """Fill the form as it was opened. ``accept_terms=None`` leaves the box empty."""
    shown = form.find("input", attrs={"name": "conditions_shown"})
    values = {
        "first_name": "Wilhelmina",
        "last_name": "Guestson",
        "email": "w.guestson@example.org",
        "guests": 0,
        "website": "",
        "form_ts": int(time.time()) - 10,
        "accept_terms": "on",
        **({"conditions_shown": shown["value"]} if shown else {}),
        **data,
    }
    return client.post(
        event.url + "register/", {name: value for name, value in values.items() if value is not None}
    )


def edit(page, **fields):
    for name, value in fields.items():
        setattr(page, name, value)
    page.save_revision().publish()


# ---------------------------------------------------------------------------
# The box and its link
# ---------------------------------------------------------------------------


def test_the_link_opens_the_conditions_in_the_language_of_the_event(reader, event):
    page = SaleConditionsPageFactory()

    for shown, conditions in [(event, page), (translate(event, "it"), translate(page, "it"))]:
        address = shown.url + "register/"
        # Also when the form comes back with an error
        for response in (reader.get(address), reader.post(address, {})):
            label = form_of(response).find("label", attrs={"for": "id_accept_terms"})
            assert [link["href"] for link in label.select("a")] == [conditions.url]
        assert "gets the money back" in reader.get(conditions.url).text


@every_theme
def test_the_link_does_not_look_like_the_text(slug, client, event):
    SaleConditionsPageFactory()
    styled = StyledPage(slug, "light", client.get(event.url + "register/").text)

    link = styled.soup.select_one('label[for="id_accept_terms"] a')

    assert "underline" in (styled.property(link, "text-decoration") or "")


@pytest.fixture()
def in_italian(event):
    """The form of an event that is only in English, opened with the menu in Italian."""
    Locale.objects.get_or_create(language_code="it")
    return SimpleNamespace(url=f"/it{event.url}")


def conditions_link(client, address):
    label = form_of(client.get(address.url + "register/")).find(
        "label", attrs={"for": "id_accept_terms"}
    )
    return label.a["href"]


def test_an_event_that_is_not_translated_has_the_conditions_of_the_visitor(reader, in_italian):
    page = SaleConditionsPageFactory()
    italian = translate(page, "it")
    edit(italian, title="Condizioni di vendita", body="<p>Chi rinuncia riceve i soldi.</p>")
    assert conditions_link(reader, in_italian) == italian.url

    assert send(reader, in_italian, open_form(reader, in_italian)).status_code == 302

    version = EventRegistration.objects.get().conditions
    assert (version.language, version.title, version.text) == (
        "it",
        "Condizioni di vendita",
        "<p>Chi rinuncia riceve i soldi.</p>",
    )


@pytest.mark.parametrize("state", ["none", "draft", "alias"])
def test_without_that_language_the_conditions_are_the_ones_of_the_event(
    reader, in_italian, state
):
    page = SaleConditionsPageFactory()
    if state == "draft":
        translate(page, "it").unpublish()
    if state == "alias":  # The address is Italian and the text is still English.
        italian = Locale.objects.get(language_code="it")
        page.copy_for_translation(italian, copy_parents=True, alias=True)

    assert conditions_link(reader, in_italian) == page.url
    assert send(reader, in_italian, open_form(reader, in_italian)).status_code == 302
    assert EventRegistration.objects.get().conditions.language == "en"


def test_a_free_event_has_nothing_to_accept(reader):
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=0)

    form = open_form(reader, event)
    assert not form.find(id="id_accept_terms")
    assert form.find("button", type="submit").get_text(strip=True) == "Register"

    send(reader, event, form, accept_terms=None)
    assert EventRegistration.objects.get().conditions is None


def test_only_the_passenger_pays(reader):
    SaleConditionsPageFactory()

    form = open_form(reader, EventPageFactory(base_fee=0, passenger_fee=20))

    assert form.find(id="id_accept_terms")
    assert form.find("button", type="submit").get_text() == TO_PAY


def test_the_privacy_notice_is_apart(reader, event):
    privacy = PrivacyPageFactory()
    SaleConditionsPageFactory()

    form = open_form(reader, event)

    link = form.find("a", href=privacy.url)
    assert link.find_parent("fieldset") is None
    assert not link.find_parent("label")


def test_no_privacy_page_no_link(reader, event):
    SaleConditionsPageFactory()
    form = open_form(reader, event)
    assert "How we handle your data" not in form.text


@pytest.mark.parametrize("taken", [0, 2], ids=["places left", "full"])
def test_the_button_names_the_payment(reader, taken):
    """Without JavaScript too. The script adds the amount, because the form can change it."""
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=50, max_attendees=2)
    EventRegistrationFactory.create_batch(taken, event=event)

    form = open_form(reader, event)

    button = form.find("button", type="submit")
    assert button.get_text() == TO_PAY
    assert button["data-places"] == str(2 - taken)
    assert button["data-pay"] == "Register and pay {amount} €"
    assert button["data-wait"] == "Join the waiting list: {amount} € if you get a place"
    assert button["data-free"] == "Register"
    # Right before it: what, when and how much.
    review = button.find_previous_sibling()
    assert review["id"] == "register-review"
    assert event.title in review.text
    assert str(event.start_date.year) in review.text
    assert review.find(id="review-total").get_text() == "50.00"


def test_an_event_without_places_to_count_has_no_waiting_list(reader, event):
    SaleConditionsPageFactory()
    assert open_form(reader, event).find("button", type="submit")["data-places"] == ""


def test_the_button_of_a_free_event(reader):
    button = open_form(reader, EventPageFactory(base_fee=0)).find("button", type="submit")
    assert button.get_text() == "Register"
    assert not any("pay" in str(value) for value in button.attrs.values())


@pytest.mark.parametrize("fee", [50, 0])
def test_a_paid_event_says_so_next_to_the_price(reader, fee):
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=fee)

    price = soup(reader.get(event.url)).select_one(".page-event-detail__price")
    form_price = soup(reader.get(event.url + "register/")).select_one(
        ".register-pricing__row--total"
    )

    assert ("Paid event" in form_price.text) == bool(fee)
    assert bool(price and "Paid event" in price.parent.text) == bool(fee)


def test_the_page_shows_the_price_if_only_the_passenger_pays(reader):
    event = EventPageFactory(base_fee=0, passenger_fee=20)

    price = soup(reader.get(event.url)).select_one(".page-event-detail__price")

    assert " ".join(price.parent.text.split()) == "Passenger: 20.00 € Paid event"


@pytest.mark.parametrize("who", ["member", "guest"])
def test_the_buttons_that_start_the_payment_say_so(client, events_area_page, payment_settings, who):
    guest = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = EventRegistrationFactory(
        event=EventPageFactory(base_fee=50), payment_amount=50, **guest
    )
    address = guest_url(registration)
    if who == "member":
        client.force_login(registration.user)
        address = events_area_url("payment_choice", args=[registration.pk])

    buttons = soup(client.get(address)).select("button[name=provider]")

    assert [button["value"] for button in buttons] == ["stripe", "paypal", "bank_transfer"]
    assert all("Pay " in " ".join(button.text.split()) for button in buttons)


# ---------------------------------------------------------------------------
# What the registration keeps
# ---------------------------------------------------------------------------


def test_the_registration_keeps_the_text_and_the_moment(reader, event):
    page = SaleConditionsPageFactory()

    assert send(reader, event, open_form(reader, event)).status_code == 302

    registration = EventRegistration.objects.get()
    assert abs(registration.conditions_accepted_at - timezone.now()) < timedelta(minutes=1)
    version = registration.conditions
    assert (version.language, version.title, version.text, version.published_at) == (
        "en",
        page.title,
        page.body,
        page.last_published_at,
    )

    # The page changes and goes: what was accepted does not.
    edit(page, body="<p>Nobody gets the money back.</p>")
    page.delete()
    registration.refresh_from_db()
    assert "gets the money back" in registration.conditions.text
    assert "Nobody" not in registration.conditions.text


def test_the_same_text_is_stored_once_and_a_new_text_is_a_new_version(client, event):
    page = SaleConditionsPageFactory()
    for change in ({}, {}, {"body": "<p>Nobody gets the money back.</p>"}):
        if change:
            edit(page, **change)
        client.force_login(ClubUserFactory())
        send(client, event, open_form(client, event))

    versions = [registration.conditions_id for registration in EventRegistration.objects.order_by("pk")]
    assert versions[0] == versions[1] != versions[2]
    assert AcceptedConditions.objects.count() == 2


def test_an_accepted_text_cannot_be_deleted(reader, event):
    SaleConditionsPageFactory()
    send(reader, event, open_form(reader, event))
    with pytest.raises(ProtectedError):
        AcceptedConditions.objects.get().delete()


def test_the_box_is_required(reader, event):
    SaleConditionsPageFactory()

    form = form_of(send(reader, event, open_form(reader, event), accept_terms=None))

    assert form.find(id="id_accept_terms")["aria-invalid"] == "true"
    assert "Accept the conditions of sale to register." in form.find(id="id_accept_terms_error").text
    assert not EventRegistration.objects.exists()
    assert not AcceptedConditions.objects.exists()


def test_the_text_changes_while_the_form_is_open(reader, event):
    """Nobody accepts a text that was not there to read."""
    page = SaleConditionsPageFactory()
    opened = open_form(reader, event)
    edit(page, body="<p>Nobody gets the money back.</p>")

    form = form_of(send(reader, event, opened))

    assert not EventRegistration.objects.exists()
    assert "have changed since you opened this page" in form.find(id="id_accept_terms_error").text
    assert not form.find(id="id_accept_terms").has_attr("checked")

    assert send(reader, event, form).status_code == 302
    assert EventRegistration.objects.get().conditions.published_at


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------


MISSING = "Registrations for events with a price are closed: the conditions of sale are missing"


@pytest.fixture()
def staff(client):
    def sign_in(*permissions, **fields):
        user = ClubUserFactory(is_staff=True, **fields)
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=["access_admin", *permissions])
        )
        client.force_login(user)
        return client

    return sign_in


def home_panel(client):
    return client.get(reverse("wagtailadmin_home")).text


def test_the_panel_says_that_the_conditions_are_missing(staff, event):
    client = staff(is_superuser=True)
    html = home_panel(client)
    assert MISSING in html

    address = re.search(r'href="([^"]*/saleconditionspage/[^"]*)"', html)[1]
    assert client.get(address).status_code == 200

    # The link opens the draft when there is one
    page = SaleConditionsPageFactory(live=False)
    html = home_panel(client)
    assert MISSING in html
    assert f'href="{reverse("wagtailadmin_pages:edit", args=[page.pk])}"' in html

    edit(page)
    assert MISSING not in home_panel(client)

    # Who cannot open the page cannot register either.
    PageViewRestriction.objects.create(page=page, restriction_type=PageViewRestriction.LOGIN)
    assert MISSING in home_panel(client)


def test_who_manages_the_registrations_sees_it_without_the_link(staff, event):
    html = home_panel(staff("change_eventregistration"))
    assert MISSING in html
    assert "saleconditionspage" not in html


def test_who_does_something_else_does_not_see_it(staff, event):
    assert MISSING not in home_panel(staff())


@pytest.mark.parametrize(
    "fields",
    [
        {"base_fee": 0},
        {"base_fee": 0, "passenger_fee": 20, "passenger_included": True},
        {"base_fee": 50, "registration_open": False},
        {"base_fee": 50, "live": False},
        {"base_fee": 50, "start_date": timezone.now() - timedelta(days=2)},
    ],
    ids=["free", "passenger included", "closed", "draft", "over"],
)
def test_nothing_is_missing_without_an_event_to_pay(staff, fields):
    EventPageFactory(**fields)
    assert MISSING not in home_panel(staff(is_superuser=True))


def test_the_registration_shows_the_accepted_text_to_staff(reader, event):
    SaleConditionsPageFactory()
    send(reader, event, open_form(reader, event))
    registration = EventRegistration.objects.get()
    before = EventRegistrationFactory(event=event)

    reader.force_login(ClubUserFactory(is_superuser=True, is_staff=True))
    html = reader.get(reverse("eventregistrations:edit", args=[registration.pk])).text
    assert "Show the text that was accepted" in html
    assert "Who cancels two weeks before gets the money back." in html

    html = reader.get(reverse("eventregistrations:edit", args=[before.pk])).text
    assert "Show the text that was accepted" not in html
