"""Maps, videos and images of other sites wait for a click.

What happens after the click is in static/js/on-click.js, checked in its source:
the test image has no JavaScript runtime.
"""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from wagtail.embeds.models import Embed
from wagtail.models import Page, Site

from apps.core.templatetags import on_click_tags
from apps.factories import (
    ContactPageFactory,
    EventPageFactory,
    ExternalEventFactory,
    FederatedClubFactory,
)
from apps.federation.models import ExternalEvent, FederatedClub, FederationInfoPage
from apps.members.models import MembersAreaPage
from apps.places.models import PlaceIndexPage, PlacePage
from apps.website.blocks.hero import HeroVideoBlock
from apps.website.blocks.media import MapBlock
from apps.website.blocks.route import RouteBlock
from apps.website.models import PartnerPage, SiteSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

IMG = "<img src=x onerror=alert(1)>"
SCRIPT = (Path(settings.BASE_DIR) / "static/js/on-click.js").read_text()
AID_SCRIPT = (Path(settings.BASE_DIR) / "static/js/aid-map.js").read_text()


class Boxes(HTMLParser):
    """The boxes that wait for a click, and what is inside <template>."""

    def __init__(self, html):
        super().__init__()
        self.boxes, self.waiting, self.shown = [], [], []
        self._templates = self._depth = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self._templates += tag == "template"
        if attrs.get("class") == "on-click":
            self.boxes.append({"map": attrs.get("data-map"), "links": [], "buttons": []})
        elif self.boxes and tag == "button" and "on-click__button" in attrs["class"]:
            self.boxes[-1]["buttons"].append(attrs)
        elif self.boxes and tag == "a" and attrs.get("class") == "on-click__link":
            self.boxes[-1]["links"].append(attrs["href"])
        if tag in ("iframe", "video", "img", "script"):
            (self.waiting if self._templates else self.shown).append(attrs.get("src"))

    def handle_endtag(self, tag):
        self._templates -= tag == "template"


def box_of(html):
    [box] = Boxes(html).boxes
    [button] = box["buttons"]
    assert button["type"] == "button"
    return box


def points_of(html):
    return json.loads(box_of(html)["map"])


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


# ── Maps ─────────────────────────────────────────────────────────────────


def test_the_map_of_an_event(client):
    event = EventPageFactory(
        location_name=IMG, location_address="Via Roma 1", location_coordinates="45.5,9.25"
    )

    html = client.get(event.url).content.decode()

    assert points_of(html) == {
        "points": [
            {
                "at": [45.5, 9.25],
                "title": IMG,
                "lines": ["Via Roma 1"],
                "directions": {
                    "text": "Get directions",
                    "url": "https://maps.google.com/maps?daddr=45.5,9.25",
                },
            }
        ],
        "zoom": 14,
        "line": False,
    }
    assert box_of(html)["links"] == [
        "https://www.openstreetmap.org/?mlat=45.5&mlon=9.25#map=14/45.5/9.25"
    ]
    assert "x" not in Boxes(html).shown


def test_the_map_of_a_partner(client, home):
    partner = home.add_child(
        instance=PartnerPage(
            title=IMG,
            slug="partner",
            address="Via Roma 1",
            contact_city="Lecco",
            latitude=45.5,
            longitude=9.25,
        )
    )

    html = client.get(partner.url).content.decode()

    [point] = points_of(html)["points"]
    assert (point["title"], point["lines"]) == (IMG, ["Via Roma 1", "Lecco"])
    assert "x" not in Boxes(html).shown


def test_the_maps_of_the_places(client, home):
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places-x"))
    for number, title in enumerate((IMG, "Lake")):
        index.add_child(
            instance=PlacePage(
                title=title, slug=f"place-{number}", latitude="45.5", longitude=9 + number
            )
        )
    place = PlacePage.objects.get(slug="place-0")

    one = points_of(client.get(place.url).content.decode())
    index_html = client.get(index.url).content.decode()

    assert one["points"] == [{"at": [45.5, 9.0], "title": IMG, "lines": []}]
    points = {point["title"]: point for point in points_of(index_html)["points"]}
    assert set(points) == {IMG, "Lake"}
    assert points[IMG]["url"] == place.url
    [link] = box_of(index_html)["links"]
    assert link == (
        "https://www.openstreetmap.org/?minlon=9.0&minlat=45.5&maxlon=10.0&maxlat=45.5"
    )


def test_an_index_without_places_has_no_map(client, home):
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places-x"))

    assert Boxes(client.get(index.url).content.decode()).boxes == []


def test_the_map_block():
    block = MapBlock()

    html = block.render(block.to_python({"coordinates": "45.5, 9.25", "zoom": 9}))

    assert points_of(html) == {
        "points": [{"at": [45.5, 9.25], "title": "", "lines": []}],
        "zoom": 9,
        "line": False,
    }


@pytest.mark.parametrize("coordinates", ["Lecco", "45.5", "nan,9", "95,9", "45.5,9.25,1"])
def test_wrong_coordinates_give_no_map(coordinates):
    block = MapBlock()

    html = block.render(block.to_python({"coordinates": coordinates, "address": "Lecco"}))

    assert Boxes(html).boxes == []
    assert "Lecco" in html


def test_the_map_of_a_route_has_a_line_and_the_numbers_of_the_stops():
    block = RouteBlock()
    waypoints = [
        {"name": 'Bar "da Gigi"', "coordinates": "45.5,9.25", "notes": "L'ultimo <b>caffè</b>"},
        {"name": "Nowhere", "coordinates": "x"},
        {"name": "Stelvio", "coordinates": "46.5,10.4"},
    ]

    data = points_of(block.render(block.to_python({"title": "Alps", "waypoints": waypoints})))

    assert data["line"] is True
    assert [(point["title"], point["lines"]) for point in data["points"]] == [
        ('1. Bar "da Gigi"', ["L'ultimo <b>caffè</b>"]),
        ("3. Stelvio", []),
    ]


def test_the_map_of_the_contact_page(client):
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.map_default_center = "45.5,9.25"
    site_settings.save()

    html = client.get(ContactPageFactory().url).content.decode()

    found = Boxes(html)
    assert len(found.boxes) == 1
    assert [src for src in found.waiting if "openstreetmap" in src]
    assert not [src for src in found.shown if src and "openstreetmap" in src]
    assert "https://www.openstreetmap.org/?mlat=45.5" in html


def test_the_map_of_the_aid_form(client, active_member, home):
    home.add_child(instance=MembersAreaPage(title="Members", slug="members-x"))
    client.force_login(active_member)

    html = client.get("/en/members-x/aid/").content.decode()

    assert '<template id="geocoder-map"' in html
    assert box_of(html)["links"] == ["https://www.openstreetmap.org/"]


def test_the_map_in_the_admin(admin_client):
    html = admin_client.get("/admin/").content.decode()

    assert '<template id="geocoder-map"' in html
    assert "js/on-click.js" in html
    assert "leaflet.js" in html
    assert not [src for src in Boxes(html).shown if src and "leaflet" in src]


def test_names_go_into_the_popups_as_text():
    assert "textContent" in SCRIPT
    assert "innerHTML" not in SCRIPT
    assert "insertAdjacentHTML" not in SCRIPT


def test_the_zoom_buttons_do_not_cover_a_popup():
    """The buttons of Leaflet are 34 pixels wide, 10 from the edge of the map."""
    for script in (SCRIPT, AID_SCRIPT):
        [room] = re.findall(r"autoPanPaddingTopLeft: \[(\d+), \d+\]", script)
        assert int(room) >= 44
    # The searched place, and the helpers
    assert AID_SCRIPT.count("bindPopup(") == AID_SCRIPT.count(", popupRoom())") == 2


def test_searched_place_is_text_in_the_popup_of_the_aid_map():
    assert "bindPopup('<b>' + escapeHtml(locationInput" in AID_SCRIPT


# ── Videos ───────────────────────────────────────────────────────────────


def embed(**values):
    values = {
        "url": "https://www.youtube.com/watch?v=abc",
        "html": '<iframe src="https://www.youtube.com/embed/abc"></iframe>',
        "type": "video",
        "provider_name": "YouTube",
        "width": 200,
        "height": 113,
        **values,
    }
    return render_to_string("wagtailembeds/embed_frontend.html", {"embed": Embed(**values)})


def test_an_embedded_video():
    html = embed()

    found = Boxes(html)
    assert found.waiting == ["https://www.youtube.com/embed/abc"]
    assert found.shown == []
    assert box_of(html)["links"] == ["https://www.youtube.com/watch?v=abc"]
    assert "YouTube" in html
    assert "Show the video" in html


def test_other_embedded_content_without_the_name_of_the_site():
    html = embed(type="rich", provider_name="", url="https://post.example/1")

    assert "Show the content" in html
    assert "post.example" in html


@pytest.mark.parametrize(
    "address, waits",
    [
        ("https://video.example/ride.mp4", True),
        ("http://testserver/media/ride.mp4", False),
    ],
)
def test_the_video_at_the_top_of_a_page(rf, address, waits):
    block = HeroVideoBlock()

    html = block.render(
        block.to_python({"video_url": address, "title": "Ride"}),
        context={"request": rf.get("/")},
    )

    found = Boxes(html)
    assert len(found.boxes) == waits
    assert ("<template" in html) == waits
    assert f'<source src="{address}"' in html


# ── The address of the site ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "address, host",
    [
        ("/static/logo.svg", ""),
        ("http://testserver/media/logo.png", ""),
        ("https://TESTSERVER/media/logo.png", ""),
        ("https://partner.example/logo.png", "partner.example"),
        ("//partner.example:8443/logo.png", "partner.example"),
        ("", ""),
        (None, ""),
    ],
)
def test_the_host_of_an_address_outside_the_site(rf, address, host):
    assert on_click_tags.other_site({"request": rf.get("/")}, address) == host


def test_without_a_request_every_full_address_is_outside():
    assert on_click_tags.other_site({}, "https://partner.example/a.png") == "partner.example"
    assert on_click_tags.other_site({}, "/static/a.png") == ""


# ── Images of the partner clubs ──────────────────────────────────────────


LOGO = "https://partner.example/logo.png"
PICTURE = "https://partner.example/ride.jpg"


@pytest.fixture()
def partner_page(home):
    page = home.add_child(instance=FederationInfoPage(title="Partners", slug="partners-x"))
    club = FederatedClubFactory(name="Garda", logo_url=LOGO)
    ExternalEventFactory(source_club=club, image_url=PICTURE, is_approved=True)
    return page


def test_the_logos_of_the_partners(client, partner_page):
    FederatedClubFactory(name="Pisa", logo_url="/static/img/federation/pisa.svg")

    html = client.get(partner_page.url).content.decode()

    found = Boxes(html)
    assert len(found.boxes) == 1
    assert found.waiting == [LOGO]
    assert "/static/img/federation/pisa.svg" in found.shown
    assert LOGO not in found.shown


def test_the_images_of_the_partner_events(client, active_member, partner_page):
    client.force_login(active_member)
    event = ExternalEvent.objects.get()
    events = f"{partner_page.url}events/"

    pages = [events, f"{events}{event.source_club.short_code}/{event.pk}/"]

    for page in pages:
        response = client.get(page)
        assert response.status_code == 200, page
        found = Boxes(response.content.decode())
        assert found.waiting == [PICTURE], page
        assert PICTURE not in found.shown
        assert [len(box["buttons"]) for box in found.boxes] == [1]


def test_no_box_when_the_partners_have_no_images(client, active_member, partner_page):
    client.force_login(active_member)
    ExternalEvent.objects.update(image_url="")
    FederatedClub.objects.update(logo_url="")

    for page in (partner_page.url, f"{partner_page.url}events/"):
        assert Boxes(client.get(page).content.decode()).boxes == []
