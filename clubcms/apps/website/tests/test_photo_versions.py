"""The versions of a photo are made when a browser asks for them, not when the page opens."""

import pytest
from bs4 import BeautifulSoup
from wagtail.images import get_image_model
from wagtail.models import Collection, Page

from apps.core.demo import reload
from apps.factories import ImageFactory
from apps.website.models import GalleryPage

pytestmark = pytest.mark.django_db

Rendition = get_image_model().get_rendition_model()


@pytest.fixture()
def album(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    root = Collection.get_first_root_node()
    albums = root.add_child(instance=Collection(name="Gallery albums"))
    album = albums.add_child(instance=Collection(name="Rally"))
    album.photo = ImageFactory(title="Curve", collection=album)
    album.page = Page.objects.filter(depth=2).first().add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )
    return album


def photo_link(client, album):
    html = client.get(album.page.url, {"album": album.pk}).content.decode()
    return BeautifulSoup(html, "html.parser").select_one("a[data-lightbox-src]")


def test_opening_an_album_makes_no_version_of_its_photos(client, album):
    link = photo_link(client, album)

    assert not Rendition.objects.filter(image=album.photo).exists()
    assert link["href"].startswith("/images/") and link.img["src"].startswith("/images/")


def test_a_version_is_made_when_it_is_asked_for(client, album):
    link = photo_link(client, album)

    for address, spec in ((link["href"], "max-1600x1200"), (link.img["src"], "fill-300x300")):
        answer = client.get(address)
        version = Rendition.objects.get(image=album.photo, filter_spec=spec)
        assert (answer.status_code, answer["Location"]) == (302, version.url)

    after = photo_link(client, album)
    large = Rendition.objects.get(image=album.photo, filter_spec="max-1600x1200")
    assert after["href"] == large.url, "once made, the page goes straight to the file"


def test_a_new_version_does_not_wait_for_a_reload_of_the_demo(client, album, settings, monkeypatch):
    """It would hold a process of the web server until the end: a few stop the site."""
    settings.DEMO_SITE = True
    link = photo_link(client, album)
    client.get(link.img["src"])
    monkeypatch.setattr(reload, "is_running", lambda: True)

    answer = client.get(link["href"])

    assert answer.status_code == 503
    assert (answer["Retry-After"], answer["Cache-Control"]) == ("60", "no-store")
    assert Rendition.objects.get(image=album.photo).filter_spec == "fill-300x300"
    assert client.get(link.img["src"]).status_code == 302, "this one was there already"
    settings.DEMO_SITE = False
    assert client.get(link["href"]).status_code == 302, "a real club has no reloads"


def test_only_the_versions_of_a_public_page_can_be_asked_for(client, album):
    """The address is signed: with it nobody reaches another photo, or another size."""
    private = album.get_parent().get_parent().add_child(instance=Collection(name="Documents scans"))
    scan = ImageFactory(title="Private scan", collection=private)
    address = photo_link(client, album)["href"]
    _, folder, signature, number, spec, name = address.split("/")
    assert (folder, number, spec) == ("images", str(album.photo.pk), "max-1600x1200")

    for wrong in (
        f"/images/{signature}/{scan.pk}/{spec}/{name}",
        f"/images/{signature}/{number}/width-4000/{name}",
        f"/images/x{signature[1:]}x/{number}/{spec}/{name}",
        f"/images//{scan.pk}/{spec}/{name}",
    ):
        assert client.get(wrong).status_code in (403, 404), wrong
    assert not Rendition.objects.filter(image=scan).exists()


def test_a_photo_without_its_file_does_not_break_the_album(client, album):
    album.photo.file.storage.delete(album.photo.file.name)

    link = photo_link(client, album)

    assert client.get(link["href"]).status_code == 410
