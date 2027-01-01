"""The code of a partner is what the partner chose: a space or a sign makes good addresses too."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Page

from apps.factories import ExternalEventFactory, FederatedClubFactory
from apps.federation.models import (
    ExternalEventComment,
    ExternalEventInterest,
    FederationInfoPage,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture
def page(client, active_member):
    client.force_login(active_member)
    home = Page.objects.get(depth=2)
    return home.add_child(instance=FederationInfoPage(title="F", slug="federation-c"))


def links_of(response):
    assert response.status_code == 200
    return [a["href"] for a in BeautifulSoup(response.content, "html.parser")("a", href=True)]


@pytest.mark.parametrize(
    "code", ["MC LECCO", "A/B", "A&B", "50%", "È#1?", "B.M.", "LECCO", "MC-LECCO_2"]
)
def test_the_addresses_of_an_event_work(client, page, code):
    event = ExternalEventFactory(
        source_club=FederatedClubFactory(name="Lecco", short_code=code), event_name="Raduno"
    )
    other = ExternalEventFactory(event_name="Motogiro")
    events = page.url + page.reverse_subpage("events_list")

    [detail] = [link for link in links_of(client.get(events)) if str(event.pk) in link]
    response = client.get(detail)
    assert response.context["event"] == event

    # The links to the events of this club only
    for start in (detail, page.url):
        only_club = [link for link in links_of(client.get(start)) if "?club=" in link]
        titles = [client.get(link).content.decode() for link in only_club]
        assert any(event.event_name in title for title in titles)
        assert sum(other.event_name not in title for title in titles) == 1

    client.post(detail + "interest/", {"interest_level": "going"})
    client.post(detail + "comment/", {"content": "See you there"})
    assert ExternalEventInterest.objects.get().external_event == event
    comment = ExternalEventComment.objects.get()
    client.post(detail + "comment/delete/", {"comment_id": comment.pk})
    comment.refresh_from_db()
    assert comment.is_deleted


def test_the_address_names_the_club_of_the_event(client, page):
    event = ExternalEventFactory(source_club=FederatedClubFactory(short_code="MC LECCO"))

    for code, status in {"MC-LECCO": 200, "LECCO": 404}.items():
        url = page.url + page.reverse_subpage("event_detail", args=[code, event.pk])
        assert client.get(url).status_code == status


def test_an_address_with_half_of_the_number_of_an_event(client, page):
    url = page.url + page.reverse_subpage("event_detail", args=["LECCO", "abc-12"])

    assert client.get(url).status_code == 404
