"""Partner events in the site search: everybody finds them, an account opens them."""

import re

import pytest
from django.urls import reverse
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.factories import ClubUserFactory, ExternalEventFactory
from apps.federation.models import FederationInfoPage

pytestmark = pytest.mark.django_db

NOTE = "You need an account to open this event."


@pytest.fixture(autouse=True)
def federation_on(switch):
    switch(federation_enabled=True)


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def federation_page(home):
    return home.add_child(instance=FederationInfoPage(title="Partners", slug="partners-x"))


@pytest.fixture()
def search(client, home):
    page = home.add_child(instance=SearchPage(title="Search", slug="search-x"))

    def results(query="Lakeside"):
        html = client.get(page.url, {"q": query}).content.decode()
        return re.findall(r'<article class="search-result.*?</article>', html, re.S)

    return results


@pytest.fixture()
def event():
    return ExternalEventFactory(
        event_name="Lakeside meeting",
        detail_url="https://partner.example/events/1/",
        is_approved=True,
    )


def address(page, event):
    return page.url + page.reverse_subpage(
        "event_detail", args=[event.source_club.code_in_address, event.pk]
    )


def test_a_visitor_finds_the_event_and_reads_that_it_needs_an_account(
    client, search, event, federation_page
):
    (result,) = search()

    link = address(federation_page, event)
    assert f'href="{link}"' in result
    assert "Lakeside meeting" in result
    assert "Partner Event" in result
    assert NOTE in result
    assert client.get(link).url == f"{reverse('account_login')}?next={link}"


def test_who_has_logged_in_opens_it_without_the_note(client, search, event, federation_page):
    client.force_login(ClubUserFactory())

    (result,) = search()

    assert NOTE not in result
    assert client.get(address(federation_page, event)).status_code == 200


def test_without_the_federation_page_the_link_goes_to_the_partner(search, event):
    (result,) = search()

    assert 'href="https://partner.example/events/1/"' in result
    assert NOTE not in result


@pytest.mark.parametrize("code", ["CLUB PISA", "A&B", ""])
def test_every_club_code_leads_to_the_page_on_this_site(
    client, search, event, federation_page, code
):
    type(event.source_club).objects.update(short_code=code)
    event.refresh_from_db()
    client.force_login(ClubUserFactory())

    (result,) = search()

    link = address(federation_page, event)
    assert f'href="{link}"' in result
    assert client.get(link).status_code == 200


def test_without_any_page_the_event_still_has_its_name(search, event):
    type(event).objects.update(detail_url="")

    (result,) = search()

    assert "Lakeside meeting" in result
    assert "href=" not in result


@pytest.mark.parametrize("change", [{"is_approved": False}, {"is_hidden": True}])
def test_the_search_leaves_out_what_the_staff_did_not_publish(search, event, change):
    type(event).objects.update(**change)

    assert search() == []


def test_nothing_from_partners_while_the_federation_is_off(search, event, switch):
    switch(federation_enabled=False)

    assert search() == []
