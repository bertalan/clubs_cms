"""The search of the helpers around a place: the place stays out of the logs."""

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage

pytestmark = pytest.mark.django_db

BERGAMO = {"location": "Via Roma, Bergamo", "lat": "45.695", "lng": "9.686", "radius": "25"}


@pytest.fixture
def aid_page(all_functions_on):
    home = Page.objects.get(depth=2)
    return home.add_child(instance=MutualAidPage(title="Help", slug="help"))


@pytest.fixture
def helpers():
    """One in Bergamo and one in Rome, both with an exact position."""
    for name, position in (("Bergamo", "45.69,9.67"), ("Roma", "41.9,12.5")):
        helper = ClubUserFactory(
            membership_expiry=timezone.localdate(),
            aid_available=True,
            aid_location_city=name,
            aid_coordinates=position,
        )
        AidPrivacySettings.objects.create(user=helper, show_exact_location=True)


@pytest.fixture
def browser(aid_page):
    """A member, with the CSRF check of the site online."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(ClubUserFactory(membership_expiry=timezone.localdate()))
    return client


def form_of(html):
    return BeautifulSoup(html, "html.parser").select_one("#aid-search-form")


def test_the_form_sends_the_place_out_of_the_address(browser, aid_page, helpers):
    form = form_of(browser.get(aid_page.url).content)
    assert (form["method"], form.get("action")) == ("post", None)
    token = {"csrfmiddlewaretoken": form.select_one("[name=csrfmiddlewaretoken]")["value"]}
    assert {field["name"] for field in form.select("input[name], select[name]")} == {
        *token, *BERGAMO,
    }  # fmt: skip

    answer = browser.post(aid_page.url, BERGAMO | token)

    assert answer.status_code == 200
    assert [helper["city"] for helper in answer.context["all_helpers"]] == ["Bergamo"]
    shown = form_of(answer.content)
    assert shown.select_one("#aid-search-location")["value"] == BERGAMO["location"]
    assert shown.select_one("#aid-search-lat")["value"] == BERGAMO["lat"]
    assert "within 25 km of Via Roma, Bergamo" in " ".join(answer.text.split())


def test_the_map_asks_for_the_helpers_in_the_same_way(browser, aid_page, helpers):
    form = form_of(browser.get(aid_page.url).content)
    token = {"csrfmiddlewaretoken": form.select_one("[name=csrfmiddlewaretoken]")["value"]}
    address = f"{aid_page.url}api/helpers/"

    near = browser.post(address, BERGAMO | token)
    everybody = browser.post(address, token | {"radius": "50"})

    assert [helper["city"] for helper in near.json()["helpers"]] == ["Bergamo"]
    assert near.json()["helpers"][0]["distance_km"] < 5
    assert len(everybody.json()["helpers"]) == 2


def test_the_page_says_who_receives_the_words(browser, aid_page):
    soup = BeautifulSoup(browser.get(aid_page.url).content, "html.parser")

    text = soup.select_one("#aid-search-source").get_text(strip=True)

    assert text == (
        "Addresses come from OpenStreetMap. The site sends it the words that you search "
        "or your position, not who you are."
    )
    described = soup.select_one("#aid-search-location")["aria-describedby"]
    assert described == "aid-search-source"
