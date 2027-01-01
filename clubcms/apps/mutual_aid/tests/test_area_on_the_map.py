"""Who does not share the exact position is on the map as an area, and only as an area."""

import json
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.test import Client
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage
from apps.mutual_aid.geo import AREA_ERROR_KM, area_centre, haversine_km
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_open_requests import availability_url, form_data
from apps.mutual_aid.tests.test_who_sees_helpers import NEXT_YEAR, NOT_MEMBERS, addresses

__all__ = ["availability_url"]  # fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

# Two points of one area, almost 7 km from each other, and the centre of the area.
HOME = "45.6612,9.6534"
SAME_AREA = "45.7421,9.7411"
CENTRE = [45.7, 9.7]
START = {"lat": "45.5", "lng": "9.5", "radius": "50", "location": "Crema"}
# The digits of HOME, whole or cut after the second one, with a point or a comma.
HOME_DIGITS = re.compile(r"(?<!\d)(45[.,]66|9[.,]65)")


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="area-on-the-map")
    )


@pytest.fixture
def member(client):
    viewer = ClubUserFactory(membership_expiry=NEXT_YEAR)
    client.force_login(viewer)
    return viewer


def map_data(client, aid_page, search=None):
    return client.post(aid_page.url + "api/helpers/", search or {})


def share(helper, exact=True):
    AidPrivacySettings.objects.update_or_create(
        user=helper, defaults={"show_exact_location": exact}
    )


def text_of(soup, selector):
    return " ".join(soup.select_one(selector).get_text().split())


# ---------------------------------------------------------------------------
# The exact position never leaves the server
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("search", [None, START])
@pytest.mark.parametrize(
    "one, other",
    [(HOME, SAME_AREA), ("51.4779,0.0312", "51.4612,-0.0298")],
    ids=["Bergamo", "the meridian of Greenwich"],
)
def test_two_points_of_one_area_give_the_same_answer(client, aid_page, member, one, other, search):
    """Not equal: identical. In JSON 0.0 and -0.0 are two texts, and tell the side."""
    search = search and search | dict(zip(("lat", "lng"), one.split(",")), radius="100")
    [helper] = add_helpers(1, position=one)

    def answers():
        page = BeautifulSoup(client.post(aid_page.url, search or {}).content, "html.parser")
        return (
            map_data(client, aid_page, search).content,
            str(page.select_one("#aid-map-note")),
            str(page.select_one(".aid-grid")),
        )

    before = answers()
    assert b'"area"' in before[0]
    helper.aid_coordinates = other
    helper.save()

    assert answers() == before


@pytest.mark.parametrize("staff", [False, True])
def test_no_answer_has_the_position_whole_or_cut(aid_page, availability_url, staff):
    """Every address of the roadside help and of the members area, for who can read the most."""
    [helper] = add_helpers(1, position=HOME)
    client = Client()
    client.force_login(ClubUserFactory(membership_expiry=NEXT_YEAR, is_staff=staff))
    area = MembersAreaPage.objects.get()
    urls = [*addresses(aid_page, helper).values()] + [
        area.url + area.reverse_subpage(route.name)
        for route in area.get_subpage_urls()
        if not route.pattern.regex.groupindex
    ]
    assert area.url + "directory/" in urls

    def found():
        return [
            url
            for url in urls
            for answer in (
                client.get(url, follow=True),
                client.get(url, START, follow=True),
                client.post(url, START, follow=True),
            )
            if HOME_DIGITS.search(answer.content.decode(errors="ignore"))
        ]

    assert found() == []
    share(helper)
    assert f"{aid_page.url}api/helpers/" in found(), "the search of this test sees nothing"


def test_the_data_call_the_centre_of_an_area_by_another_name(client, aid_page, member):
    add_helpers(1, position=HOME)

    [helper] = map_data(client, aid_page, START).json()["helpers"]

    assert helper["area"] == {"centre": CENTRE, "error_km": AREA_ERROR_KM}
    assert set(helper) == {"id", "display_name", "city", "radius_km", "notes", "area"}


def test_who_turns_the_choice_off_goes_back_to_an_area(client, aid_page, availability_url, member):
    [helper] = add_helpers(1, position=HOME)
    own = Client()
    own.force_login(helper)

    def save(**choices):
        answer = own.post(availability_url, form_data(aid_coordinates=HOME) | choices)
        assert answer.status_code == 302
        [shown] = map_data(client, aid_page).json()["helpers"]
        return shown

    exact = save(show_exact_location="on")
    assert (exact["lat"], exact["lon"]) == (45.6612, 9.6534)
    assert "area" not in exact

    back = save()
    assert back["area"]["centre"] == CENTRE
    assert not {"lat", "lon"} & set(back)
    assert not HOME_DIGITS.search(json.dumps(back))


@pytest.mark.parametrize("fields", [None, *NOT_MEMBERS])
def test_who_is_not_an_active_member_reads_no_area(aid_page, fields):
    [helper] = add_helpers(1, position=HOME)
    client = Client()
    if fields:
        client.force_login(ClubUserFactory(**fields))

    for name, url in addresses(aid_page, helper).items():
        for answer in (client.get(url, follow=True), client.post(url, START, follow=True)):
            assert "centre" not in answer.text, name
            assert str(CENTRE[0]) not in answer.text, name
            assert "aid-map" not in answer.text, name


# ---------------------------------------------------------------------------
# One area for the distance and for the circle
# ---------------------------------------------------------------------------


def test_the_distance_starts_from_the_centre_of_the_circle(client, aid_page, member):
    add_helpers(1, position=HOME)

    page = client.post(aid_page.url, START)

    [shown] = map_data(client, aid_page, START).json()["helpers"]
    [card] = page.context["all_helpers"]
    assert card["distance_km"] == round(haversine_km(45.5, 9.5, *shown["area"]["centre"]))


def test_the_circle_always_contains_the_helper():
    """From the south of Europe to the north, on the corners and the sides of an area."""
    steps = [n / 1000 for n in (-49, -25, 0, 25, 49)]
    for lat, lon in ((35.5, 12.6), (-0.1, 0.1), (45.7, 9.7), (70.1, -8.2)):
        for north in steps:
            for east in steps:
                point = (lat + north, lon + east)
                assert area_centre(point) == (lat, lon)
                assert haversine_km(*point, *area_centre(point)) <= AREA_ERROR_KM


# ---------------------------------------------------------------------------
# What the page says
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("search", [None, START])
def test_the_page_counts_the_shapes_of_the_map(client, aid_page, member, search):
    for helper in add_helpers(2, position=HOME, display_name="Pin"):
        share(helper)
    add_helpers(3, position=SAME_AREA, display_name="Area")
    [nowhere] = add_helpers(1, position="", display_name="Town")
    share(nowhere)  # nothing to share

    helpers = map_data(client, aid_page, search).json()["helpers"]
    soup = BeautifulSoup(client.post(aid_page.url, search or {}).content, "html.parser")

    shapes = {
        "Pin": [h for h in helpers if "lat" in h],
        "Area": [h for h in helpers if "area" in h],
        "Town": [h for h in helpers if not {"lat", "area"} & set(h)],
    }
    assert {name: len(found) for name, found in shapes.items()} == {"Pin": 2, "Area": 3, "Town": 1}
    for name, found in shapes.items():
        assert {h["display_name"] for h in found} == {name}
    assert text_of(soup, "#aid-map-note") == (
        "2 helpers share their exact position and are on the map. "
        "3 helpers do not share their exact position: for them the map shows an area of "
        "about 8 km, as a circle. "
        "1 helper gave only the town and is not on the map: look in the list."
    )
    words = {"Pin": "On the map", "Area": "Area on the map", "Town": "Only the town"}
    cards = soup.select(".aid-card")
    assert len(cards) == 6
    for card in cards:
        name = card.select_one(".aid-card__name").get_text(strip=True)
        assert card.select_one(".aid-card__position").get_text(strip=True) == words[name]
        distance = card.select_one(".aid-card__distance")
        assert bool(distance) is bool(search and name != "Town")
        if distance:
            assert ("≈" in distance.get_text()) is (name == "Area")


def test_without_anybody_to_draw_a_sentence_takes_the_place_of_the_map(client, aid_page, member):
    def look(search=None):
        return BeautifulSoup(client.post(aid_page.url, search or {}).content, "html.parser")

    assert look().select_one("#aid-map") is None
    add_helpers(2, position="")

    soup = look()
    assert soup.select_one("#aid-map") is None
    assert soup.select_one(".on-click__button") is None
    assert text_of(soup, "#aid-map-note") == (
        "No helper gave a position, so there is no map: the list says the town of each one."
    )
    # The search needs the script, map or no map.
    assert soup.select_one("#aid-search-form")
    assert soup.select_one("script[src*='js/aid-map']")

    near = look(START)
    assert near.select_one("#aid-map .on-click__button")
    assert text_of(near, "#aid-map-note") == (
        "2 helpers gave only the town and are not on the map: look in the list."
    )

    add_helpers(1, position=HOME)
    assert look().select_one("#aid-map .on-click__button")


def test_the_script_reads_the_names_that_the_server_sends(client, aid_page, member):
    """The test image has no JavaScript runtime: this finds only a name that changed."""
    script = (Path(settings.BASE_DIR) / "static/js/aid-map.js").read_text()
    add_helpers(1, position=HOME)
    [helper] = map_data(client, aid_page).json()["helpers"]

    for name in helper["area"]:
        assert f".area.{name}" in script
    # The search of a place must work on a page without a map.
    assert "if (!mapContainer) return" not in script


# ---------------------------------------------------------------------------
# What the helper reads on the own page
# ---------------------------------------------------------------------------

AREA = "shows the members an area of about 8 km"
POINT = "shows the members your exact point"
NOT_THERE = "you are not on the map of the helpers"


@pytest.fixture
def own_sentence(client, availability_url):
    """The sentence next to the map of the own position, after what was sent."""

    def read(helper, sent=None):
        client.force_login(helper)
        answer = client.post(availability_url, sent) if sent else client.get(availability_url)
        return text_of(BeautifulSoup(answer.content, "html.parser"), "#aid-seen-by-others")

    return read


@pytest.mark.parametrize(
    "position, exact, expected",
    [(HOME, False, AREA), (HOME, True, POINT), ("", False, NOT_THERE), ("", True, NOT_THERE)],
)
def test_the_own_page_says_what_the_others_see(own_sentence, position, exact, expected):
    [helper] = add_helpers(1, position=position)
    share(helper, exact)

    sentence = own_sentence(helper)

    assert [text for text in (AREA, POINT, NOT_THERE) if text in sentence] == [expected]
    assert "“Show exact location”" in sentence, "the choice that changes it"


def test_the_sentence_follows_what_is_saved(own_sentence):
    """A form with an error saves nothing, so nothing changed for the others."""
    [helper] = add_helpers(1, position=HOME)
    wrong = form_data(aid_location_city="", aid_coordinates="", show_exact_location="on")

    assert AREA in own_sentence(helper, wrong)
    helper.refresh_from_db()
    assert helper.aid_coordinates == HOME


def test_no_help_text_promises_only_the_town(client, availability_url):
    [helper] = add_helpers(1, position=HOME)
    client.force_login(helper)
    field = client.get(availability_url).context["contacts"]["show_exact_location"]

    for text in (field.help_text, AidPrivacySettings._meta.get_field(field.name).help_text):
        assert "approximate area" in text
        assert "city" not in text
