"""Coordinates that cannot exist are refused in the panel, with words that say what is expected."""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.urls import reverse
from wagtail.blocks import StructBlockValidationError
from wagtail.models import Site

from apps.factories import ClubUserFactory, EventPageFactory
from apps.members.models import MembersAreaPage
from apps.members.tests.test_lost_updates import _what_a_browser_sends
from apps.places.models import PlaceIndexPage, PlacePage
from apps.website.blocks.media import MapBlock
from apps.website.blocks.route import WaypointBlock
from apps.website.models import EventDetailPage, PartnerIndexPage, PartnerPage, SiteSettings

pytestmark = pytest.mark.django_db

CANNOT_EXIST = ["95.0,9.19", "45.46,190", "45.4642", "45.4642;9.1900", "45,4642,9,1900", "Bergamo"]
EXPECTED = "latitude and the longitude in decimal degrees, with a comma between them"


def form_of(client, address, field):
    """What a browser sends from this page. A text with blocks is empty here: it needs a script."""
    page = BeautifulSoup(client.get(address).content, "html.parser")
    sent = _what_a_browser_sends(page.find(id=f"id_{field}").find_parent("form"))
    return sent | {"body-count": "0"}


def save(client, page, **changes):
    address = reverse("wagtailadmin_pages:edit", args=[page.pk])
    field = next(iter(changes))
    return client.post(address, form_of(client, address, field) | changes)


def saved(page):
    return type(page).objects.get(pk=page.pk).get_latest_revision_as_object()


def errors_of(answer):
    return {name: str(texts[0]) for name, texts in answer.context["form"].errors.items()}


@pytest.fixture
def event(db):
    return EventPageFactory(location_name="Square", location_coordinates="45.5,9.25")


@pytest.fixture
def place(db):
    home = Site.objects.get(is_default_site=True).root_page
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places"))
    place = PlacePage(title="Square", slug="square", latitude="45.5", longitude="9.25")
    return index.add_child(instance=place)


# ---------------------------------------------------------------------------
# An event
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("wrong", CANNOT_EXIST)
def test_an_event_refuses_coordinates_that_cannot_exist(admin_client, event, wrong):
    answer = save(admin_client, event, location_coordinates=wrong)

    assert EXPECTED in errors_of(answer)["location_coordinates"]
    assert saved(event).location_coordinates == "45.5,9.25"


@pytest.mark.parametrize("right", ["45.4642,9.1900", " 45.4642, 9.1900 ", "-33.9,-70.1", ""])
def test_an_event_keeps_the_others(admin_client, event, right):
    answer = save(admin_client, event, location_coordinates=right)

    assert answer.status_code == 302, errors_of(answer)
    assert saved(event).location_coordinates == right.strip()


def test_an_old_event_with_wrong_ones_can_get_other_changes(admin_client, event):
    EventDetailPage.objects.filter(pk=event.pk).update(location_coordinates="Bergamo")

    answer = save(admin_client, event, location_name="Station")

    assert answer.status_code == 302, errors_of(answer)
    assert saved(event).location_name == "Station"


@pytest.mark.parametrize("numbers", [(95.0, 9.25), (45.5, 190.0), (float("nan"), 9.25)])
def test_an_old_event_in_an_impossible_place_has_no_position(client, event, numbers):
    """Older versions saved the two numbers without a check."""
    latitude, longitude = numbers
    EventDetailPage.objects.update(latitude=latitude, longitude=longitude)

    for page in (EventDetailPage.objects.get(), event.specific_class.objects.only("title").get()):
        # With only one of the two there is no map, and the search by distance skips the event.
        assert None in (page.latitude, page.longitude)
    assert "event-map" not in client.get(event.url).text


def test_an_event_keeps_no_numbers_of_a_place_that_cannot_exist(event):
    assert (event.latitude, event.longitude) == (45.5, 9.25)

    event.location_coordinates = "95.0,9.25"
    event.save()

    assert (event.latitude, event.longitude) == (None, None)


# ---------------------------------------------------------------------------
# A place
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes, field, words",
    [
        ({"latitude": "95"}, "latitude", "from -90 to 90"),
        ({"latitude": "-90.1"}, "latitude", "from -90 to 90"),
        ({"longitude": "190"}, "longitude", "from -180 to 180"),
        ({"longitude": ""}, "longitude", "Write both coordinates, or none"),
        ({"latitude": ""}, "latitude", "Write both coordinates, or none"),
    ],
)
def test_a_place_refuses_coordinates_that_cannot_exist(admin_client, place, changes, field, words):
    answer = save(admin_client, place, **changes)

    errors = errors_of(answer)
    assert list(errors) == [field]
    assert words in errors[field]
    assert saved(place).latitude == place.latitude


@pytest.mark.parametrize(
    "right",
    [
        {"latitude": "46.1", "longitude": "11.2"},
        {"latitude": "-90", "longitude": "180"},
        {"latitude": "", "longitude": ""},
    ],
)
def test_a_place_keeps_the_others(admin_client, place, right):
    answer = save(admin_client, place, **right)

    assert answer.status_code == 302, errors_of(answer)
    assert str(float(saved(place).latitude or 0)) == str(float(right["latitude"] or 0))


def test_an_old_place_with_wrong_ones_can_get_other_changes(admin_client, place):
    PlacePage.objects.filter(pk=place.pk).update(latitude=95)

    answer = save(admin_client, place, city="Bergamo")

    assert answer.status_code == 302, errors_of(answer)
    assert saved(place).city == "Bergamo"


# ---------------------------------------------------------------------------
# The centre of the map
# ---------------------------------------------------------------------------


@pytest.fixture
def centre(admin_client):
    site = Site.objects.get(is_default_site=True)
    address = reverse("wagtailsettings:edit", args=["website", "sitesettings", site.pk])

    def write(**changes):
        sent = form_of(admin_client, address, "map_default_center")
        return admin_client.post(address, sent | changes)

    return write


def stored_centre():
    site = Site.objects.get(is_default_site=True)
    return SiteSettings.objects.filter(site=site).values_list("map_default_center", flat=True).get()


@pytest.mark.parametrize("wrong", CANNOT_EXIST)
def test_the_centre_of_the_map_has_to_exist(centre, wrong):
    assert centre(map_default_center="45.5,9.25").status_code == 302

    answer = centre(map_default_center=wrong)

    assert EXPECTED in errors_of(answer)["map_default_center"]
    assert stored_centre() == "45.5,9.25"


def test_a_site_can_have_no_centre_and_an_old_one_stays(centre):
    assert centre(map_default_center="45.5,9.25").status_code == 302
    assert centre(map_default_center="").status_code == 302
    assert stored_centre() == ""
    SiteSettings.objects.update(map_default_center="Bergamo")

    assert centre(tagline="Hello").status_code == 302

    assert SiteSettings.objects.get(map_default_center="Bergamo").tagline == "Hello"


# ---------------------------------------------------------------------------
# A partner, and the maps in the text of a page
# ---------------------------------------------------------------------------


def test_a_partner_refuses_coordinates_that_cannot_exist(admin_client, db):
    home = Site.objects.get(is_default_site=True).root_page
    index = home.add_child(instance=PartnerIndexPage(title="Partners", slug="partners"))
    partner = index.add_child(instance=PartnerPage(title="Garage", slug="garage"))

    wrong = errors_of(save(admin_client, partner, latitude="95", longitude="9.25"))
    alone = errors_of(save(admin_client, partner, latitude="45.5", longitude=""))
    right = save(admin_client, partner, latitude="45.5", longitude="9.25")

    assert "from -90 to 90" in wrong["latitude"]
    assert "Write both coordinates, or none" in alone["longitude"]
    assert right.status_code == 302, errors_of(right)


def refused(block, **value):
    with pytest.raises(StructBlockValidationError) as error:
        block.clean(block.to_python(value))
    return {name: each.messages[0] for name, each in error.value.block_errors.items()}


@pytest.mark.parametrize("wrong", CANNOT_EXIST)
def test_a_map_and_a_stop_refuse_coordinates_that_cannot_exist(wrong):
    stop = {"name": "Pass", "coordinates": wrong}

    assert EXPECTED in refused(MapBlock(), coordinates=wrong)["coordinates"]
    assert EXPECTED in refused(WaypointBlock(), **stop)["coordinates"]


def test_the_other_mistakes_of_the_block_are_there_too():
    mistakes = refused(WaypointBlock(), name="", coordinates="Bergamo")

    assert set(mistakes) == {"name", "coordinates"}
    assert "required" in refused(MapBlock(), coordinates="")["coordinates"]


def test_a_map_keeps_the_others():
    block = MapBlock()

    cleaned = block.clean(block.to_python({"coordinates": "45.4642, 9.1900"}))

    assert cleaned["coordinates"] == "45.4642, 9.1900"


# ---------------------------------------------------------------------------
# The search for an address
# ---------------------------------------------------------------------------


def test_the_script_of_the_search_knows_the_fields_of_a_place(admin_client, place):
    page = admin_client.get(reverse("wagtailadmin_pages:edit", args=[place.pk]))
    html = BeautifulSoup(page.content, "html.parser")
    script = (Path(settings.BASE_DIR) / "static/js/admin_geocoder.js").read_text()

    assert html.find("script", src=lambda src: src and "admin_geocoder" in src)
    for field in ("latitude", "longitude", "address", "city"):
        assert html.find(id=f"id_{field}")
        assert f"'id_{field}'" in script


@pytest.mark.parametrize("wrong", CANNOT_EXIST)
def test_an_old_centre_that_cannot_exist_is_no_centre(wrong):
    old = SiteSettings(map_default_center=wrong)
    assert (old.map_embed_url, old.map_link_url) == ("", "")


def test_the_centre_is_on_the_map():
    settings = SiteSettings(map_default_center="45.5, 9.25")
    assert "marker=45.5,9.25" in settings.map_embed_url
    assert "#map=16/45.5/9.25" in settings.map_link_url


# ---------------------------------------------------------------------------
# A member who offers roadside help
# ---------------------------------------------------------------------------


@pytest.fixture
def helper(db):
    return ClubUserFactory(
        aid_available=True, aid_location_city="Bergamo", aid_coordinates="45.5,9.25"
    )


def staff_save(client, member, **changes):
    address = reverse("clubusers:edit", args=[member.pk])
    return client.post(address, form_of(client, address, "aid_coordinates") | changes)


@pytest.fixture
def own_page(client, helper, all_functions_on):
    home = Site.objects.get(is_default_site=True).root_page
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    client.force_login(helper)
    return area.url + area.reverse_subpage("aid")


def position_of(member):
    member.refresh_from_db()
    return member.aid_coordinates


@pytest.mark.parametrize("wrong", CANNOT_EXIST)
def test_the_position_of_a_member_is_checked_too(admin_client, client, helper, own_page, wrong):
    by_staff = staff_save(admin_client, helper, aid_coordinates=wrong)
    sent = form_of(client, own_page, "aid_coordinates")
    by_the_member = client.post(own_page, sent | {"aid_coordinates": wrong})

    for answer in (by_staff, by_the_member):
        assert EXPECTED in errors_of(answer)["aid_coordinates"]
    assert position_of(helper) == "45.5,9.25"


@pytest.mark.parametrize("right", ["45.4642,9.1900", ""])
def test_the_position_of_a_member_can_change(admin_client, client, helper, own_page, right):
    assert staff_save(admin_client, helper, aid_coordinates=right).status_code == 302
    assert position_of(helper) == right

    sent = form_of(client, own_page, "aid_coordinates")
    assert client.post(own_page, sent | {"aid_coordinates": "44,8"}).status_code == 302
    assert position_of(helper) == "44,8"


def test_an_old_wrong_position_stops_only_who_changes_it(admin_client, client, helper, own_page):
    type(helper).objects.update(aid_coordinates="95,9")

    page = client.get(own_page)
    assert "data-initial-lat" not in page.text
    assert staff_save(admin_client, helper, city="Lecco").status_code == 302
    sent = form_of(client, own_page, "aid_coordinates")
    assert client.post(own_page, sent | {"aid_radius_km": "40"}).status_code == 302

    assert position_of(helper) == "95,9"
    assert (helper.city, helper.aid_radius_km) == ("Lecco", 40)
