"""The map and the number of the page speak of the same helpers, and say who has no pin."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, add_helpers
from apps.mutual_aid.tests.test_who_sees_helpers import NEXT_YEAR

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

ROME = "41.9028,12.4964"
NEAR_BERGAMO = {"lat": "45.69", "lng": "9.67", "radius": "50", "location": "Bergamo"}
NOBODY_ON_THE_MAP = "Nobody here shares the exact position, so the map shows no one."


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="map-and-count")
    )


@pytest.fixture
def look(client, aid_page):
    """What a member reads on the page, and what the map receives."""
    client.force_login(ClubUserFactory(membership_expiry=NEXT_YEAR))

    def read(search=None):
        page = client.post(aid_page.url, search or {})
        answer = client.post(aid_page.url + "api/helpers/", search or {}).json()
        return BeautifulSoup(page.content, "html.parser"), answer

    return read


def with_a_pin(number, *args, **fields):
    helpers = add_helpers(number, *args, **fields)
    for helper in helpers:
        AidPrivacySettings.objects.create(user=helper, show_exact_location=True)
    return helpers


def note(soup):
    return " ".join(soup.select_one("#aid-map-note").get_text().split())


@pytest.mark.parametrize("search", [None, NEAR_BERGAMO])
def test_the_map_and_the_page_have_the_same_helpers(look, search):
    with_a_pin(2)
    add_helpers(3)
    with_a_pin(1, "Rome", ROME)
    add_helpers(1, "Rome", ROME)

    soup, answer = look(search)

    cards = soup.select(".aid-card__title-link")
    assert len(cards) == answer["total"] == (5 if search else 7)
    pins = [helper for helper in answer["helpers"] if "lat" in helper]
    assert note(soup) == (
        f"{len(pins)} helpers share their exact position and are on the map. "
        f"{len(cards) - len(pins)} helpers share only their town: you find them in the list."
    )


def test_the_note_of_one_helper(look):
    with_a_pin(1)
    add_helpers(1)

    assert note(look()[0]) == (
        "1 helper shares the exact position and is on the map. "
        "1 helper shares only the town: you find them in the list."
    )


def test_an_empty_map_says_why(look):
    assert note(look()[0]) == "No helpers are currently available."

    add_helpers(2)

    soup, _answer = look()
    assert note(soup) == (
        f"{NOBODY_ON_THE_MAP} 2 helpers share only their town: you find them in the list."
    )
    assert soup.select_one("#aid-map")["aria-describedby"] == "aid-map-note"


def test_each_card_says_if_the_helper_is_on_the_map(look):
    with_a_pin(1, display_name="Pin")
    add_helpers(1, display_name="Town")

    cards = {
        card.select_one(".aid-card__name").get_text(strip=True): card.get_text()
        for card in look()[0].select(".aid-card")
    }

    assert "On the map" in cards["Pin"] and "Only the town" not in cards["Pin"]
    assert "Only the town" in cards["Town"] and "On the map" not in cards["Town"]


def test_who_shares_the_position_without_giving_it_has_no_pin(look):
    with_a_pin(1, position="")

    soup, answer = look()

    assert "lat" not in answer["helpers"][0]
    assert note(soup).startswith(NOBODY_ON_THE_MAP)


def test_the_number_near_a_place_counts_only_who_is_near(look):
    """Nobody knows where the others are: the list has them at the end, and says it."""
    add_helpers(2)
    add_helpers(1, "Bergamo", "")

    soup, answer = look(NEAR_BERGAMO)

    summary = " ".join(soup.select_one(".aid-search__results-summary").get_text().split())
    assert summary.startswith("2 helpers found within 50 km of Bergamo")
    assert "1 other helper gave no position: check the town." in summary
    assert len(soup.select(".aid-card__title-link")) == answer["total"] == 3


def test_the_map_does_not_learn_a_position_that_is_not_shared(look):
    """The distance of the page is of the area. The map has not even that."""
    add_helpers(1, "Lecco", LECCO)

    [helper] = look(NEAR_BERGAMO)[1]["helpers"]

    assert not {"lat", "lon", "distance_km"} & set(helper)


def test_the_map_says_when_it_could_not_read_the_helpers(look):
    texts = look()[0].select_one("#aid-map").attrs

    assert texts["data-msg-failed"] == "The map could not read the helpers. Use the list below."
