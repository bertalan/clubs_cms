"""Leaflet popups are HTML: names and addresses go into them as text.

The scripts that run only in the browser are checked in their source: the test
image has no JavaScript runtime.
"""

from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from wagtail.models import Page

from apps.places.models import PlaceIndexPage, PlacePage
from apps.website.models import PartnerPage

pytestmark = pytest.mark.django_db

IMG = "<img src=x onerror=alert(1)>"
# IMG in a JavaScript string that becomes HTML: with and without its own escaping
IMG_AS_TEXT = "\\u0026lt\\u003Bimg src"
IMG_AS_HTML = "\\u003Cimg src"


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


def test_partner_data_is_text_in_the_map_popup(client, home):
    partner = home.add_child(
        instance=PartnerPage(
            title=IMG,
            slug="partner",
            address=IMG,
            contact_city=IMG,
            latitude=45.5,
            longitude=9.25,
        )
    )

    content = client.get(partner.url).content.decode()

    assert "bindPopup" in content
    assert IMG_AS_HTML not in content
    assert content.count(IMG_AS_TEXT) == 3


def test_place_title_is_text_in_the_map_popup(client, home):
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places-x"))
    place = index.add_child(
        instance=PlacePage(title=IMG, slug="place", latitude="45.5", longitude="9.25")
    )

    content = client.get(place.url).content.decode()

    assert f'bindPopup("{IMG_AS_TEXT}' in content


@pytest.mark.parametrize(
    "template, built_html",
    [
        ("places/includes/map_widget.html", "' + name + '"),
        ("website/blocks/route_block.html", "wp.name + '"),
        ("website/blocks/route_block.html", "'<br>' + wp.notes"),
    ],
)
def test_popup_scripts_do_not_build_html_from_names(template, built_html):
    content = render_to_string(template, {"geojson": "{}"})

    assert "bindPopup" in content
    assert built_html not in content


def test_searched_place_is_text_in_the_popup_of_the_aid_map():
    script = (Path(settings.BASE_DIR) / "static/js/aid-map.js").read_text()

    assert "bindPopup('<b>' + escapeHtml(locationInput" in script
