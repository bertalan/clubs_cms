"""The gallery shows only the albums of its own collection."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.images import get_image_model
from wagtail.models import Collection, Page

from apps.factories import ImageFactory
from apps.website.models import GalleryPage

pytestmark = pytest.mark.django_db


@pytest.fixture()
def root():
    return Collection.get_first_root_node()


@pytest.fixture()
def gallery(root):
    albums = root.add_child(instance=Collection(name="Gallery albums"))
    home = Page.objects.filter(depth=2).first()
    return home.add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )


@pytest.fixture()
def album(gallery):
    collection = gallery.root_collection.add_child(instance=Collection(name="Rally"))
    ImageFactory(title="Public photo", collection=collection)
    return collection


def test_album_of_the_gallery_is_shown(client, gallery, album):
    html = client.get(gallery.url, {"album": album.pk}).content.decode()

    assert "Public photo" in html


def test_images_of_the_root_collection_are_not_an_album(client, gallery, root):
    """Approved photos not filed in an album yet, covers and logos live there."""
    ImageFactory(title="Unfiled photo", collection=root)

    assert client.get(gallery.url, {"album": root.pk}).status_code == 404


def test_index_lists_only_the_albums_of_the_gallery(client, gallery, album, root):
    ImageFactory(title="Unfiled photo", collection=root)
    other = root.add_child(instance=Collection(name="Documents scans"))
    ImageFactory(title="Private scan", collection=other)

    response = client.get(gallery.url)

    assert [item["id"] for item in response.context["albums"]] == [album.pk]
    html = response.content.decode()
    assert "Rally" in html
    assert "Unfiled photo" not in html and "Documents scans" not in html


def test_collection_inside_an_album_gives_404(client, gallery, album):
    nested = album.add_child(instance=Collection(name="Drafts"))
    ImageFactory(title="Draft photo", collection=nested)

    assert client.get(gallery.url, {"album": nested.pk}).status_code == 404


def test_newest_photos_come_first(client, gallery, album):
    photos = [photo.pk for photo in ImageFactory.create_batch(3, collection=album)]
    now = timezone.now()
    images = get_image_model().objects
    images.filter(collection=album).update(created_at=now)
    images.filter(pk=photos[1]).update(created_at=now + timedelta(hours=1))

    response = client.get(gallery.url, {"album": album.pk})
    shown = [photo.pk for photo in response.context["photos"]]

    first = images.get(title="Public photo").pk
    assert shown == [photos[1], first, photos[0], photos[2]]


def test_collection_outside_the_gallery_gives_404(client, gallery, root):
    private = root.add_child(instance=Collection(name="Documents scans"))
    ImageFactory(title="Private scan", collection=private)

    assert client.get(gallery.url, {"album": private.pk}).status_code == 404


def test_gallery_without_a_collection_has_no_albums(client, gallery, root):
    gallery.root_collection = None
    gallery.save()
    other = root.add_child(instance=Collection(name="Documents scans"))
    ImageFactory(title="Private scan", collection=other)

    response = client.get(gallery.url)

    assert response.status_code == 200
    assert response.context["albums"] == []
    assert "Documents scans" not in response.content.decode()
    for collection in (other, root):
        assert client.get(gallery.url, {"album": collection.pk}).status_code == 404


@pytest.mark.parametrize("value", ["abc", "0", "-1", "1.5", "9" * 30, "1\x00"])
def test_invalid_album_number_gives_404(client, gallery, value):
    assert client.get(gallery.url, {"album": value}).status_code == 404


def test_page_links_stay_in_the_album(client, gallery, album):
    """They led to the list of the albums: nobody could reach the 25th photo."""
    for number in range(24):
        ImageFactory(title=f"Photo {number}", collection=album)

    soup = BeautifulSoup(client.get(gallery.url, {"album": album.pk}).content, "html.parser")

    links = {link["href"] for link in soup.select(".pagination a")}
    assert links == {f"?album={album.pk}&page=2"}
    second = client.get(gallery.url + links.pop())
    assert len(second.context["photos"]) == 1


def test_lightbox_does_not_build_html_from_the_photo_title(client, gallery, album):
    title = "<img src=x onerror=alert(1)>"
    ImageFactory(title=title, collection=album)

    html = client.get(gallery.url, {"album": album.pk}).content.decode()

    # The browser undoes the escaping of the attribute the script reads.
    assert 'data-lightbox-caption="&lt;img src=x' in html
    assert title not in html
    assert "innerHTML" not in html
