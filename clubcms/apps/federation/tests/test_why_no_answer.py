"""Who cannot answer a partner event, or comment on it, reads what the card is missing."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory, ContactPageFactory, ExternalEventFactory
from apps.federation.models import (
    ExternalEventComment,
    ExternalEventInterest,
    FederationInfoPage,
)
from apps.website.models import MembershipPlansPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

INTEREST = "Only active members can express interest in partner events."
COMMENTS = "Only active members can post comments."
DAY = timezone.localdate()

CARDS = pytest.mark.parametrize(
    "fields, reason, link",
    [
        ({}, "Your account has no membership.", "/plans/"),
        ({"membership_expiry": DAY - timedelta(days=9)}, "Your membership expired on", "/plans/"),
        (
            {"membership_expiry": DAY + timedelta(days=9), "card_status": "suspended"},
            "Your card is suspended: to use it again, contact the club.",
            "/contact/",
        ),
        ({"card_status": "terminated"}, "Your card is no longer valid", "/plans/"),
    ],
    ids=["none", "expired", "suspended", "terminated"],
)


@pytest.fixture
def address():
    home = Page.objects.get(depth=2)
    home.add_child(instance=MembershipPlansPage(title="Plans", slug="plans"))
    ContactPageFactory(slug="contact")
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-y"))
    event = ExternalEventFactory()
    return page.url + page.reverse_subpage(
        "event_detail", args=[event.source_club.code_in_address, event.pk]
    )


def main_of(response):
    return BeautifulSoup(response.content, "html.parser").main


@CARDS
def test_the_event_says_why_and_what_to_do(client, address, fields, reason, link):
    client.force_login(ClubUserFactory(**fields))

    page = main_of(client.get(address))

    interest = page.select_one(".interest-section")
    assert INTEREST in interest.text and reason in interest.text
    assert interest.select_one(".refusal a")["href"].endswith(link)
    comments = page.select_one(".comments-section")
    assert COMMENTS in comments.text and reason in comments.text
    assert not page.select("[name=interest_level], [name=content]")


@CARDS
@pytest.mark.parametrize("route, rule", [("interest/", INTEREST), ("comment/", COMMENTS)])
def test_the_refusal_says_the_same(client, address, fields, reason, link, route, rule):
    client.force_login(ClubUserFactory(**fields))

    response = client.post(address + route, {"interest_level": "going", "content": "Hello"})

    assert response.status_code == 403
    page = main_of(response)
    assert rule in page.text and reason in page.text
    assert any(anchor["href"].endswith(link) for anchor in page.select("a[href]"))
    assert not ExternalEventInterest.objects.exists() and not ExternalEventComment.objects.exists()


def test_an_active_member_reads_no_refusal(client, address, active_member):
    client.force_login(active_member)

    page = main_of(client.get(address))

    assert not page.select(".refusal")
    assert COMMENTS not in page.text
    assert page.select("[name=interest_level]") and page.select("[name=content]")
