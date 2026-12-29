"""The price on the page, on the form and on the registration is one price."""

import re
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.events.models import EventRegistration, PricingTier
from apps.website.models import EventDetailPage

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=0)
HOUR = timedelta(hours=1)
START = NOW + timedelta(days=30)

# (discount, days before the start): the event starts 30 days from NOW.
TIERS = {
    "no tier": [],
    "small tier": [(5, 10)],
    "big tier": [(30, 10)],
    "tier ends now": [(30, 30)],
    "tier over": [(30, 40)],
}
EARLY_BIRD = {
    "none": (0, None),
    "before": (20, NOW + HOUR),
    "on": (20, NOW),
    "after": (20, NOW - HOUR),
}


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)


def make_event(tiers=(), early_bird=(0, None), **fields):
    """An event at 25.50: every discount leaves fractions of a cent."""
    home = Page.objects.filter(depth=2).first()
    values = {
        "title": "Rally",
        "slug": "rally",
        "start_date": START,
        "registration_open": True,
        "base_fee": Decimal("25.50"),
        "member_discount_percent": 10,
        "passenger_fee": Decimal("12.35"),
        "passenger_member_discount_percent": 7,
        "early_bird_discount": early_bird[0],
        "early_bird_deadline": early_bird[1],
        **fields,
    }
    event = home.add_child(instance=EventDetailPage(**values))
    for discount, days in tiers:
        PricingTier.objects.create(
            event_page=event, discount_percent=discount, days_before=days, label="Tier"
        )
    return event


def amount(html, pattern):
    """The number shown right after the pattern."""
    found = re.search(pattern + r"\D*?(\d+[.,]\d\d)\b", html)
    assert found, pattern
    return Decimal(found[1].replace(",", "."))


def page_price(html):
    return amount(html, r'class="page-event-detail__price">')


def post_registration(client, event, has_passenger=False, guests=0, **extra):
    data = {
        "accept_terms": "on",
        "guests": guests,
        "first_name": "Maria",
        "last_name": "Rossi",
        "email": "maria@example.org",
        "form_ts": int(time.time()) - 60,
        **extra,
    }
    if has_passenger:
        data |= {
            "has_passenger": "on",
            "passenger_first_name": "Marco",
            "passenger_last_name": "Verdi",
        }
    return client.post(event.url + "register/", data)


def register(client, event, **data):
    response = post_registration(client, event, **data)
    assert response.status_code == 302, response.context["form"].errors
    return EventRegistration.objects.get(event=event)


@pytest.mark.parametrize("has_passenger", [False, True], ids=["alone", "passenger"])
@pytest.mark.parametrize("who", ["guest", "member"])
@pytest.mark.parametrize("early_bird", EARLY_BIRD)
@pytest.mark.parametrize("tier", TIERS)
def test_shown_price_is_the_stored_amount(
    client, active_member, tier, early_bird, who, has_passenger
):
    event = make_event(TIERS[tier], EARLY_BIRD[early_bird])
    if who == "member":
        client.force_login(active_member)

    on_page = page_price(client.get(event.url).content.decode())
    form = client.get(event.url + "register/").content.decode()
    per_person = amount(form, 'id="review-per-person">')
    passenger = amount(form, 'id="review-passenger-price" hidden>')
    registration = register(client, event, has_passenger=has_passenger, guests=1)

    assert on_page == per_person
    expected = per_person * 2 + (passenger if has_passenger else 0)
    assert registration.payment_amount == expected
    registration.refresh_from_db()
    assert registration.payment_amount == expected


@pytest.mark.parametrize(
    "tier, early_bird, discount",
    [
        ("no tier", "before", 20),
        ("no tier", "on", 20),
        ("no tier", "after", 0),
        ("small tier", "before", 20),
        ("small tier", "after", 5),
        ("big tier", "before", 30),
        ("tier ends now", "none", 30),
        ("tier over", "before", 20),
        ("tier over", "none", 0),
    ],
)
@pytest.mark.parametrize("who, member_discount", [("guest", 0), ("member", 15)])
def test_best_time_discount_is_added_to_the_member_discount(
    client, active_member, tier, early_bird, discount, who, member_discount
):
    event = make_event(
        TIERS[tier], EARLY_BIRD[early_bird], base_fee=Decimal("100.00")
    )
    if who == "member":
        client.force_login(active_member)

    html = client.get(event.url).content.decode()

    assert page_price(html) == 100 - discount - member_discount


def test_early_bird_label_ends_with_the_discount(client):
    event = make_event(early_bird=EARLY_BIRD["before"])
    assert "page-event-detail__early-bird" in client.get(event.url).content.decode()

    event.early_bird_deadline = NOW - HOUR
    event.save()

    assert "page-event-detail__early-bird" not in client.get(event.url).content.decode()


def test_registration_form_names_the_early_bird(client):
    event = make_event(early_bird=EARLY_BIRD["before"])

    html = client.get(event.url + "register/").content.decode()

    assert re.search(r"<span>Early bird</span>\s*<span>-20%</span>", html)


def test_guest_reads_the_price_a_member_pays(client, active_member):
    event = make_event(early_bird=EARLY_BIRD["before"], member_discount_percent=15)
    html = client.get(event.url).content.decode()
    for_members = amount(html, r'class="page-event-detail__member-discount">')

    client.force_login(active_member)
    html = client.get(event.url).content.decode()

    assert page_price(html) == for_members
    assert "page-event-detail__member-discount" not in html


def test_structured_data_gives_the_price_of_the_page(client):
    event = make_event(early_bird=EARLY_BIRD["before"])

    html = client.get(event.url).content.decode()

    assert amount(html, r'"price":') == page_price(html) == Decimal("20.40")


def test_confirmation_email_gives_the_stored_amount(client, mailoutbox):
    event = make_event(TIERS["small tier"], EARLY_BIRD["before"])

    registration = register(client, event, has_passenger=True, guests=2)

    html = [
        body
        for mail in mailoutbox
        for body, kind in mail.alternatives
        if kind == "text/html"
    ]
    assert html
    assert str(registration.payment_amount) in html[0]


@pytest.mark.parametrize("guests", [-1, -5, 21])
def test_number_of_guests_out_of_range_is_refused(client, guests):
    """With -1 guests the total was 0 and the registration counted as paid."""
    event = make_event()

    response = post_registration(client, event, guests=guests)

    assert "guests" in response.context["form"].errors
    assert not EventRegistration.objects.exists()
