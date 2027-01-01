"""The language menu opens the same place in the other language, or the nearest parent."""

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.urls import reverse
from django.utils.translation import override
from wagtail.models import Locale, Site

from apps.events.guests import guest_url
from apps.factories import (
    EventPageFactory,
    EventRegistrationFactory,
    EventsAreaPageFactory,
    PageFactory,
    translate,
)
from apps.website.models import EventsPage, NewsletterPage, SentNewsletter

pytestmark = pytest.mark.django_db


class EventsPageFactory(PageFactory):
    class Meta:
        model = EventsPage

    title = "Events"
    slug = "all-events"


class NewsletterPageFactory(PageFactory):
    class Meta:
        model = NewsletterPage

    title = "Newsletter"
    slug = "letters"


@pytest.fixture(autouse=True)
def site_address():
    Locale.objects.get_or_create(language_code="it")
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()


def soup_of(client, address):
    response = client.get(address)
    assert response.status_code == 200, address
    return BeautifulSoup(response.content, "html.parser")


def menu(soup):
    return {link["data-lang"]: link["href"] for link in soup.select("a[data-lang]")}


def head_links(soup):
    """The addresses in the head for search engines, without the name of the site."""
    links = soup.head.select("link[rel=alternate][hreflang], link[rel=canonical]")
    found = {link.get("hreflang", "canonical"): link["href"] for link in links}
    found["og:url"] = soup.head.select_one("meta[property='og:url']")["content"]
    return {name: url.removeprefix("http://testserver") for name, url in found.items()}


def test_a_page(client):
    page = EventPageFactory()
    italian = translate(page, "it")

    soup = soup_of(client, page.url)

    assert menu(soup) == {"en": page.url, "it": italian.url}
    assert head_links(soup) == {
        "en": page.url,
        "it": italian.url,
        "x-default": page.url,
        "canonical": page.url,
        "og:url": page.url,
    }


def test_a_sub_page(client):
    page = EventPageFactory()
    italian = translate(page, "it")
    here, there = f"{page.url}register/", f"{italian.url}register/"

    soup = soup_of(client, here)

    assert menu(soup) == {"en": here, "it": there}
    assert head_links(soup) == {
        "en": here, "it": there, "x-default": here, "canonical": here, "og:url": here,
    }
    assert client.get(there).status_code == 200


def test_filters_and_page_numbers_go_along_but_not_in_the_head(client):
    page = EventsPageFactory()
    italian = translate(page, "it")

    soup = soup_of(client, f"{page.url}?show=past&page=2&q=anna%40example.org")

    assert menu(soup)["it"] == f"{italian.url}?show=past&page=2&q=anna%40example.org"
    assert set(head_links(soup).values()) == {page.url, italian.url}


def test_the_address_of_a_guest_stays_out_of_the_head(client):
    page = EventPageFactory()
    italian = translate(page, "it")
    registration = EventRegistrationFactory(event=page, user=None, email="ada@example.org")
    here = guest_url(registration)
    there = here.replace(page.url, italian.url)

    soup = soup_of(client, here)

    assert menu(soup) == {"en": here, "it": there}
    assert set(head_links(soup).values()) == {page.url, italian.url}
    assert client.get(there).status_code == 200


def test_a_sub_page_for_members(client, active_member):
    area = EventsAreaPageFactory()
    italian = translate(area, "it")
    client.force_login(active_member)

    soup = soup_of(client, f"{area.url}my-events/archive/?page=1")

    assert menu(soup)["it"] == f"{italian.url}my-events/archive/?page=1"


def test_a_sub_page_that_does_not_name_its_page_in_the_template(client, switch):
    """The form of the newsletter and the pages of the uploads are drawn without ``self``."""
    switch(newsletter_enabled=True)
    page = NewsletterPageFactory()
    italian = translate(page, "it")

    soup = soup_of(client, f"{page.url}subscribe/")

    assert menu(soup) == {
        "en": f"{page.url}subscribe/", "it": f"{italian.url}subscribe/",
    }


def alternates(soup):
    links = soup.head.select("link[rel=alternate][hreflang]")
    return {link["hreflang"]: link["href"].removeprefix("http://testserver") for link in links}


@pytest.mark.parametrize("form", ["subscribe/", "unsubscribe/"])
def test_the_forms_of_the_newsletter_name_their_translations(client, switch, form):
    switch(newsletter_enabled=True)
    page = NewsletterPageFactory()
    italian = translate(page, "it")
    here, there = f"{page.url}{form}", f"{italian.url}{form}"

    for address in (here, there):
        soup = soup_of(client, f"{address}?from=home")
        assert alternates(soup) == {"en": here, "it": there, "x-default": here}


def test_a_letter_of_the_archive_does_not_name_the_archive_as_its_translation(client, switch):
    switch(newsletter_enabled=True)
    page = NewsletterPageFactory()
    translate(page, "it")
    letter = SentNewsletter.objects.create(
        subject="May", body="[]", status="sent", is_public=True
    )

    assert alternates(soup_of(client, f"{page.url}{letter.pk}/")) == {}


@pytest.mark.parametrize("name", ["newsletter_confirm", "newsletter_unsubscribe"])
def test_the_links_of_the_newsletter_emails_stay_out_of_the_head(client, switch, name):
    """They belong to one person: the token must not be in the links for search engines."""
    switch(newsletter_enabled=True)
    translate(NewsletterPageFactory(), "it")

    soup = soup_of(client, reverse(f"website:{name}", args=[1, "personal-token"]))

    assert alternates(soup) == {}
    assert "personal-token" in menu(soup)["it"]


def test_without_a_translation_it_opens_the_nearest_parent(client):
    events = EventsPageFactory()
    italian = translate(events, "it")
    page = EventPageFactory(parent=events)

    soup = soup_of(client, f"{page.url}register/?from=home")

    assert menu(soup)["it"] == italian.url
    link = soup.select_one("a[data-lang=it]")
    assert not link.has_attr("aria-disabled")
    assert "it" not in head_links(soup)


def test_a_draft_is_not_a_translation(client):
    events = EventsPageFactory()
    italian = translate(events, "it")
    page = EventPageFactory(parent=events)
    translate(page, "it").unpublish()

    assert menu(soup_of(client, page.url))["it"] == italian.url


def test_a_page_that_is_not_in_wagtail(client):
    with override("en"):
        here = reverse("account_login")
    with override("it"):
        there = reverse("account_login")
    assert here != there

    links = menu(soup_of(client, f"{here}?next=/en/"))

    assert links == {"en": f"{here}?next=/en/", "it": f"{there}?next=/en/"}


@pytest.mark.parametrize("address", ["nothing-here/", "ride-x/registration/1/wrong/"])
def test_a_place_that_does_not_exist_opens_the_home_page(client, address):
    translate(EventPageFactory(slug="ride-x"), "it")

    response = client.get(f"/en/{address}")

    assert response.status_code == 404
    assert menu(BeautifulSoup(response.content, "html.parser")) == {"en": "/en/", "it": "/it/"}


def refused(client, address):
    response = client.post(address)
    assert response.status_code == 403
    return menu(BeautifulSoup(response.content, "html.parser"))


def test_a_form_that_is_refused_leads_to_its_page():
    """The address of the form can be one that only takes forms: a link to it shows nothing."""
    page = EventPageFactory()
    italian = translate(page, "it")

    links = refused(Client(enforce_csrf_checks=True), f"{page.url}register/?from=home")

    assert links == {"en": page.url, "it": italian.url}


def test_a_form_that_is_refused_outside_wagtail_leads_to_the_home_page():
    with override("en"):
        address = reverse("account_logout")

    links = refused(Client(enforce_csrf_checks=True), address)

    assert links == {"en": "/en/", "it": "/it/"}


def test_a_page_that_is_refused_keeps_its_address(client, active_member):
    """Outside Wagtail the same address says no in the other language too."""
    client.force_login(active_member)
    with override("en"):
        here = reverse("website:verify_member")
    with override("it"):
        there = reverse("website:verify_member")

    response = client.get(here)

    assert response.status_code == 403
    assert menu(BeautifulSoup(response.content, "html.parser")) == {"en": here, "it": there}
