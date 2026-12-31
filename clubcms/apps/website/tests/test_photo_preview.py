"""A click on a photo opens it over the page, in every theme and in every gallery."""

import re
from decimal import Decimal
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from wagtail.models import Collection, Page

from apps.factories import ImageFactory
from apps.places.models import PlaceGalleryImage, PlaceIndexPage, PlacePage
from apps.website.blocks.media import GalleryBlock
from apps.website.models import GalleryPage

SCRIPT = "js/photo-preview.js"
CSS = Path(settings.BASE_DIR) / "static" / "css"
THEMES = sorted(CSS.glob("themes/*/main.css"))


def scripts(soup):
    return [tag for tag in soup.find_all("script", src=True) if "photo-preview" in tag["src"]]


def check_gallery(soup):
    """What js/photo-preview.js reads from the page."""
    [script] = scripts(soup)
    assert script["type"] == "module"
    grid = soup.select_one(".photo-grid[data-lightbox]")
    assert grid["data-close-label"] == "Close"
    assert grid["data-preview-label"] == "Image preview"
    assert grid["data-previous-label"] == "Previous photo"
    assert grid["data-next-label"] == "Next photo"
    assert grid["data-position-label"] == "Photo {position} of {total}"
    assert grid["data-error-label"] == "More photos could not be loaded. Try again."
    assert grid["data-missing-label"] == "This photo cannot be shown right now."
    for link in grid.select("a[data-lightbox-src]"):
        assert link["href"] == link["data-lightbox-src"], "without the script the link still works"
        assert link["data-photo"]
        assert link.img["alt"], "a screen reader has something to say"
    return grid


def shown(grid):
    return [link["data-lightbox-caption"] for link in grid.select("a[data-lightbox-src]")]


def soup_of(html):
    return BeautifulSoup(html, "html.parser")


def block(**value):
    gallery = GalleryBlock()
    images = [{"image": ImageFactory(title="Curve"), "caption": "A curve"}]
    return soup_of(gallery.render(gallery.normalize({"title": "", "images": images, **value})))


@pytest.fixture()
def gallery(db):
    root = Collection.get_first_root_node()
    albums = root.add_child(instance=Collection(name="Gallery albums"))
    return Page.objects.filter(depth=2).first().add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )


def album_of(gallery, photos):
    album = gallery.root_collection.add_child(instance=Collection(name=f"Rally {photos}"))
    for number in range(photos, 0, -1):  # the newest is shown first
        ImageFactory(title=f"Photo {number:02}", collection=album)
    return album


def test_a_photo_of_an_album_has_its_preview(client, gallery):
    album = album_of(gallery, 1)

    html = client.get(gallery.url, {"album": album.pk}).content.decode()

    grid = check_gallery(soup_of(html))
    assert shown(grid) == ["Photo 01"]
    assert (grid["data-start"], grid["data-total"]) == ("1", "1")
    assert not grid.get("data-next-page") and not grid.get("data-previous-page")


def test_a_long_album_says_where_the_other_photos_are(client, gallery):
    """The window counts the whole album and goes on to the next page."""
    album = album_of(gallery, 50)
    addresses = {number: f"?album={album.pk}&page={number}" for number in (1, 2, 3)}
    seen = []

    for number, (start, before, after) in enumerate(((1, None, 2), (25, 1, 3), (49, 2, None)), 1):
        html = client.get(f"{gallery.url}{addresses[number]}").content.decode()
        grid = check_gallery(soup_of(html))
        assert (grid["data-start"], grid["data-total"]) == (str(start), "50")
        assert grid.get("data-previous-page") == addresses.get(before)
        assert grid.get("data-next-page") == addresses.get(after)
        assert grid["id"], "the script finds the photos of the next page by the same id"
        seen += shown(grid)

    assert len(set(seen)) == 50


def test_a_photo_of_a_gallery_block_has_its_preview(db):
    """The block can be in any page: it brings its own script."""
    assert shown(check_gallery(block(lightbox=True))) == ["A curve"]


def test_a_gallery_block_without_large_photos_has_no_script(db):
    soup = block(lightbox=False)

    assert not scripts(soup)
    assert not soup.select("a")
    assert soup.select_one(".photo-grid img")


@pytest.mark.parametrize(
    "shape, size",
    [("1x1", (300, 300)), ("4x3", (300, 225)), ("16x9", (300, 169)), ("3x4", (300, 400)), ("auto", (300, 100))],
)
def test_the_block_gives_the_thumbnails_the_chosen_shape(db, shape, size):
    """With "auto" the photo keeps its own proportions: the one of the test is 60 x 20."""
    images = [{"image": ImageFactory(file__width=60, file__height=20), "caption": ""}]
    soup = block(aspect_ratio=shape, columns="6", images=images)

    section = soup.select_one(".block-gallery")
    assert (section["data-ratio"], section["data-cols"]) == (shape, "6")
    image = soup.select_one(".photo-grid img")
    assert (int(image["width"]), int(image["height"])) == size


def test_every_choice_of_the_block_has_its_style():
    """The choices of the editor were written in the page and read by nobody."""
    base = (CSS / "base.css").read_text()
    fields = GalleryBlock().child_blocks

    for name, attribute in (("columns", "data-cols"), ("aspect_ratio", "data-ratio")):
        for value, label in fields[name].field.choices:
            if value:
                assert f'.block-gallery[{attribute}="{value}"]' in base, label


def test_the_photos_of_a_place_have_their_preview(client, db):
    home = Page.objects.filter(depth=2).first()
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places"))
    place = index.add_child(instance=PlacePage(
        title="Pass", slug="pass", latitude=Decimal("46.5"), longitude=Decimal("10.4"),
    ))
    for order, caption in enumerate(("The bends", "")):
        PlaceGalleryImage.objects.create(
            page=place, image=ImageFactory(title="Curve"), caption=caption, sort_order=order
        )

    grid = check_gallery(soup_of(client.get(place.url).content.decode()))

    assert shown(grid) == ["The bends", ""]


def test_the_script_exists():
    assert (Path(settings.BASE_DIR) / "static" / SCRIPT).is_file()


def test_the_preview_has_its_style_in_the_part_common_to_all_themes():
    """It was only in the Clubs theme: with the others the photo opened below the footer."""
    base = (CSS / "base.css").read_text()

    parts = (
        ".lightbox[open]", ".lightbox__image", ".lightbox__close", ".lightbox__caption",
        ".photo-grid", ".photo-grid__frame", ".photo-grid__caption", ".album-card__title",
    )
    for part in parts:
        assert re.search(rf"^{re.escape(part)} \{{", base, re.M), part
    assert len(THEMES) == 6
    assert [theme.parent.name for theme in THEMES if ".lightbox" in theme.read_text()] == []
