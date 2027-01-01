"""The price on the page, on the form and on the registration is one price."""

import json
import re
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import override
from wagtail.models import Page

from apps.events.models import EventRegistration, PricingTier
from apps.events.utils import calculate_price, registration_totals
from apps.factories import ClubUserFactory, accepted_conditions
from apps.website.models import EventDetailPage, Product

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
    accepted_conditions()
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


def shown_totals(html):
    """What the script of the form can show: one row for each number of guests."""
    found = re.search(r'<script id="pricing-totals"[^>]*>(.*?)</script>', html, re.S)
    assert found, "no totals from the server"
    return json.loads(found[1])


def post_registration(client, event, has_passenger=False, guests=0, **extra):
    data = {
        **accepted_conditions(),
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


@pytest.mark.parametrize(
    "model, name",
    [
        (PricingTier, "discount_percent"),
        (Product, "discount_percent"),
        (EventDetailPage, "early_bird_discount"),
        (EventDetailPage, "member_discount_percent"),
        (EventDetailPage, "passenger_member_discount_percent"),
    ],
)
def test_a_discount_goes_from_0_to_100(model, name):
    field = model._meta.get_field(name)

    assert [field.clean(percent, None) for percent in (0, 100)] == [0, 100]
    for percent in (-1, 101):
        with pytest.raises(ValidationError):
            field.clean(percent, None)


@pytest.mark.parametrize(
    "tier, early_bird, member, plan, expected",
    [
        (-50, 0, 0, 0, 100),
        (150, 0, 0, 0, 0),
        (0, 150, 0, 0, 0),
        (0, 0, 150, 0, 0),
        (0, 0, 0, -50, 100),
        (0, 0, 0, 150, 0),
        (-50, 20, 0, 30, 50),
    ],
)
def test_a_wrong_discount_already_stored_cannot_change_the_price_beyond_its_limits(
    active_member, tier, early_bird, member, plan, expected
):
    """Before the limits the admin accepted any number."""
    active_member.products.update(discount_percent=plan)
    event = make_event(
        [(tier, 10)],
        (0, NOW + HOUR),
        base_fee=Decimal("100.00"),
        passenger_fee=Decimal("40.00"),
    )
    EventDetailPage.objects.filter(pk=event.pk).update(
        early_bird_discount=early_bird,
        member_discount_percent=member,
        passenger_member_discount_percent=member,
    )
    event = EventDetailPage.objects.get(pk=event.pk)

    pricing = calculate_price(event, active_member)

    assert pricing["final_price"] == expected
    assert 0 <= pricing["member_price"] <= 100
    assert pricing["passenger_price"] == (0 if member else 40)
    shown = [value for name, value in pricing.items() if name.endswith("_percent")]
    assert all(0 <= percent <= 100 for percent in shown), pricing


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


def test_confirmation_email_gives_the_stored_amount(
    client, mailoutbox, django_capture_on_commit_callbacks
):
    event = make_event(TIERS["small tier"], EARLY_BIRD["before"])

    with django_capture_on_commit_callbacks(execute=True):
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


@pytest.mark.parametrize("has_passenger", [False, True], ids=["alone", "passenger"])
@pytest.mark.parametrize("guests", [0, 1, 3, 20])
def test_shown_total_is_the_stored_total(client, active_member, guests, has_passenger):
    event = make_event(TIERS["small tier"], EARLY_BIRD["before"])
    client.force_login(active_member)
    html = client.get(event.url + "register/").content.decode()
    row = shown_totals(html)[guests]

    registration = register(client, event, has_passenger=has_passenger, guests=guests)

    shown = row["with_passenger" if has_passenger else "total"]
    assert Decimal(shown) == registration.payment_amount > 0


def test_totals_use_the_decimal_sign_of_the_language():
    pricing = {"final_price": Decimal("16.58"), "passenger_price": Decimal("11.49")}

    with override("it"):
        row = registration_totals(pricing)[2]

    assert row == {"guests": "33,16", "total": "49,74", "with_passenger": "61,23"}


def test_rule_higher_time_discount_plus_member_discount(client):
    """Tier 5% and early bird 20% do not add up; the member adds 10%: 30%."""
    event = make_event(
        TIERS["small tier"], EARLY_BIRD["before"], base_fee=Decimal("100.00")
    )
    member = ClubUserFactory(membership_expiry=(NOW + timedelta(days=90)).date())
    client.force_login(member)

    assert page_price(client.get(event.url).content.decode()) == Decimal("70.00")
    assert register(client, event).payment_amount == Decimal("70.00")


def test_every_accepted_number_of_guests_has_a_total(client):
    html = client.get(make_event().url + "register/").content.decode()

    accepted = int(re.search(r'name="guests"[^>]*max="(\d+)"', html)[1])
    assert len(shown_totals(html)) == accepted + 1


def test_script_of_the_form_does_not_calculate(client):
    html = client.get(make_event().url + "register/").content.decode()
    script = html[html.index("function updateTotal"):]
    script = script[: script.index("</script>")]

    assert not re.search(r"toFixed|parseFloat|Number\(", html)
    assert not re.search(r"[*]\s*[\w(]|\+=|-=", re.sub(r"/[*].*?[*]/", "", script, flags=re.S))


def test_a_row_that_waits_for_a_guest_or_a_passenger_is_really_hidden(client):
    """A class that gives the row its display shows it again: "Guests: 0" stood in the price."""
    page = BeautifulSoup(client.get(make_event().url + "register/").content, "html.parser")
    rows = page.select(".register-pricing__rows > [hidden]")

    assert [row["id"] for row in rows] == [
        "pricing-passenger-row", "pricing-guests-row", "pricing-total-row"
    ]
    assert not any(row.has_attr("class") for row in rows)
    assert all(row.select_one(".register-pricing__row") for row in rows)


def test_the_form_writes_every_amount_in_one_way(client):
    """The price said "25,50 €" and the summary of the same page "€ 25,50"."""
    html = client.get(make_event().url + "register/").content.decode()
    page = BeautifulSoup(html, "html.parser")

    assert "25.50\xa0€" in page.select_one(".register-pricing").get_text()
    assert "25.50\xa0€" in page.select_one("#register-review").get_text()
    assert not re.search(r"€\s*\d", page.select_one("section.page-register").get_text())
    assert "× €" not in html


def test_price_that_changed_after_the_page_was_opened_is_shown_first(client):
    event = make_event(early_bird=EARLY_BIRD["before"])
    url = event.url + "register/"
    opened = re.search(r'name="price_shown" value="([^"]+)"', client.get(url).content.decode())[1]
    EventDetailPage.objects.filter(pk=event.pk).update(early_bird_deadline=NOW - HOUR)

    response = post_registration(client, event, price_shown=opened)

    html = response.content.decode()
    assert response.status_code == 200
    assert not EventRegistration.objects.exists()
    assert "The price has changed" in html
    assert amount(html, 'id="review-per-person">') == Decimal("25.50")

    now = re.search(r'name="price_shown" value="([^"]+)"', html)[1]
    assert register(client, event, price_shown=now).payment_amount == Decimal("25.50")
