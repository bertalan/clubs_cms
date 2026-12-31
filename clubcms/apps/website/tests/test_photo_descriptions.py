"""What a photo says to those who cannot see it: its description, never the name of its file."""

from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from django.template.loader import render_to_string
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ImageFactory
from apps.places.models import PlaceGalleryImage, PlaceIndexPage, PlacePage, RoutePage
from apps.website.models import (
    AboutPage,
    EventDetailPage,
    EventsPage,
    HomePage,
    NewsIndexPage,
    NewsPage,
    PartnerPage,
)

pytestmark = pytest.mark.django_db

FILE_NAME = "IMG_20260412_0042"
VIEW = "A lake between the mountains"


@pytest.fixture
def parent():
    return Page.objects.get(depth=2)


@pytest.fixture
def pictures(client):
    """A function that returns the pictures inside the content of a page."""

    def find(page):
        response = client.get(page.url, HTTP_HOST="localhost")
        assert response.status_code == 200
        found = BeautifulSoup(response.content, "html.parser").select("main img")
        assert found
        assert not [img for img in found if FILE_NAME in img["alt"]]
        return found

    return find


def _event(**fields):
    return EventDetailPage(start_date=timezone.now() + timezone.timedelta(days=9), **fields)


COVERS = {
    "news": NewsPage,
    "event": _event,
    "about": AboutPage,
    "partner": PartnerPage,
    "place": PlacePage,
    "route": RoutePage,
}


@pytest.mark.parametrize("description, alt", [(VIEW, VIEW), ("", "")], ids=["described", "bare"])
@pytest.mark.parametrize("model", COVERS.values(), ids=COVERS)
def test_a_cover_says_what_it_shows(parent, pictures, model, description, alt):
    cover = ImageFactory(title=FILE_NAME, description=description)
    page = parent.add_child(instance=model(title="Spring ride", cover_image=cover))

    assert [img["alt"] for img in pictures(page)] == [alt]


CARDS = {
    "home": (HomePage, _event),
    "events": (EventsPage, _event),
    "news": (NewsIndexPage, NewsPage),
    "places": (PlaceIndexPage, PlacePage),
}


@pytest.mark.parametrize("index, model", CARDS.values(), ids=CARDS)
def test_the_picture_of_a_card_does_not_repeat_its_title(parent, pictures, index, model):
    page = parent.add_child(instance=index(title="List", slug="list"))
    cover = ImageFactory(title=FILE_NAME, description=VIEW)
    page.add_child(instance=model(title="Spring ride", cover_image=cover))

    [picture] = pictures(page)

    assert picture["alt"] == ""
    link = picture.find_parent("a")
    if link and not link.get_text(strip=True):
        # A second link to the same page, without a name: only for the mouse.
        assert (link["aria-hidden"], link["tabindex"]) == ("true", "-1")
        named = [a for a in page_links(picture) if a is not link and a["href"] == link["href"]]
        assert "Spring ride" in [a.get_text(strip=True) for a in named]


def page_links(element):
    return element.find_parent("article").select("a")


@pytest.mark.parametrize("lightbox", [True, False])
def test_the_photos_of_a_gallery_block(lightbox):
    images = [
        {"image": ImageFactory(title=FILE_NAME, description=VIEW), "caption": "At the lake"},
        {"image": ImageFactory(title=FILE_NAME, description=VIEW), "caption": ""},
        {"image": ImageFactory(title=FILE_NAME), "caption": ""},
    ]
    content = render_to_string(
        "website/blocks/gallery_block.html",
        {"self": {"images": images, "lightbox": lightbox}, "block": SimpleNamespace(id="g")},
    )

    found = [img["alt"] for img in BeautifulSoup(content, "html.parser").select("img")]
    # The photo is the only thing in its link, which needs a name.
    assert found == ["At the lake", VIEW, "Photo" if lightbox else ""]


@pytest.mark.parametrize("caption, alt", [("At the lake", "At the lake"), ("", VIEW)])
def test_an_image_block_without_a_caption_has_its_description(caption, alt):
    block = {"image": ImageFactory(title=FILE_NAME, description=VIEW), "caption": caption}
    content = render_to_string("website/blocks/image_block.html", {"self": block})

    assert BeautifulSoup(content, "html.parser").img["alt"] == alt


def test_the_photos_of_a_place(parent, pictures):
    place = parent.add_child(instance=PlacePage(title="Rifugio"))
    for order, (caption, description) in enumerate([("The hut", VIEW), ("", VIEW), ("", "")]):
        PlaceGalleryImage.objects.create(
            page=place, sort_order=order, caption=caption,
            image=ImageFactory(title=FILE_NAME, description=description),
        )

    # Each photo is the only thing in its link, which needs a name.
    assert [img["alt"] for img in pictures(place)] == ["The hut", VIEW, "Photo"]
