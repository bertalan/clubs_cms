"""A click on a photo opens it over the page, in every theme and in every gallery."""

import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from wagtail.models import Collection, Page

from apps.factories import ImageFactory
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
    grid = soup.select_one("[data-lightbox]")
    assert grid["data-close-label"] == "Close"
    assert grid["data-preview-label"] == "Image preview"
    link = grid.select_one("a[data-lightbox-src]")
    assert link["href"] == link["data-lightbox-src"], "without the script the link still works"
    return link


def block(**value):
    gallery = GalleryBlock()
    image = {"image": ImageFactory(title="Curve"), "caption": "A curve"}
    html = gallery.render(gallery.normalize({"title": "", "images": [image], **value}))
    return BeautifulSoup(html, "html.parser")


@pytest.mark.django_db
def test_a_photo_of_an_album_has_its_preview(client):
    root = Collection.get_first_root_node()
    albums = root.add_child(instance=Collection(name="Gallery albums"))
    album = albums.add_child(instance=Collection(name="Rally"))
    ImageFactory(title="Public photo", collection=album)
    page = Page.objects.filter(depth=2).first().add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )

    html = client.get(page.url, {"album": album.pk}).content.decode()

    assert check_gallery(BeautifulSoup(html, "html.parser"))["data-lightbox-caption"] == "Public photo"


@pytest.mark.django_db
def test_a_photo_of_a_gallery_block_has_its_preview():
    """The block can be in any page: it brings its own script."""
    assert check_gallery(block(lightbox=True))["data-lightbox-caption"] == "A curve"


@pytest.mark.django_db
def test_a_gallery_block_without_large_photos_has_no_script():
    soup = block(lightbox=False)

    assert not scripts(soup)
    assert not soup.select("a")


def test_the_script_exists():
    assert (Path(settings.BASE_DIR) / "static" / SCRIPT).is_file()


def test_the_preview_has_its_style_in_the_part_common_to_all_themes():
    """It was only in the Clubs theme: with the others the photo opened below the footer."""
    base = (CSS / "base.css").read_text()

    for part in (".lightbox[open]", ".lightbox__image", ".lightbox__close", ".lightbox__caption"):
        assert re.search(rf"^{re.escape(part)} \{{", base, re.M), part
    assert len(THEMES) == 6
    assert [theme.parent.name for theme in THEMES if ".lightbox" in theme.read_text()] == []
