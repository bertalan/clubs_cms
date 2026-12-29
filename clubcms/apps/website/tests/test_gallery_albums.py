"""The gallery shows only the albums of its own collection."""

import pytest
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
    """Photos waiting for approval live there."""
    ImageFactory(title="Unapproved photo", collection=root)

    assert client.get(gallery.url, {"album": root.pk}).status_code == 404


def test_collection_outside_the_gallery_gives_404(client, gallery, root):
    private = root.add_child(instance=Collection(name="Documents scans"))
    ImageFactory(title="Private scan", collection=private)

    assert client.get(gallery.url, {"album": private.pk}).status_code == 404


def test_gallery_without_a_collection_uses_the_children_of_root(client, gallery, root):
    gallery.root_collection = None
    gallery.save()
    album = root.add_child(instance=Collection(name="Trips"))
    ImageFactory(title="Trip photo", collection=album)

    assert client.get(gallery.url, {"album": album.pk}).status_code == 200
    assert client.get(gallery.url, {"album": root.pk}).status_code == 404


@pytest.mark.parametrize("value", ["abc", "0", "-1", "1.5", "9" * 30, "1\x00"])
def test_invalid_album_number_gives_404(client, gallery, value):
    assert client.get(gallery.url, {"album": value}).status_code == 404
