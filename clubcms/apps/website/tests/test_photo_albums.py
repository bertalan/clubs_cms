"""An approved photo goes into the album of its event, and the gallery shows it."""

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import override
from wagtail.models import Collection, Locale, Page, PageViewRestriction

from apps.factories import ImageFactory, PhotoUploadFactory
from apps.website.models import EventDetailPage, EventsPage, GalleryPage

pytestmark = pytest.mark.django_db


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def albums():
    """The collection whose children are the albums of the gallery."""
    root = Collection.get_first_root_node()
    return root.add_child(instance=Collection(name="Gallery albums"))


@pytest.fixture()
def gallery(home, albums):
    return home.add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )


@pytest.fixture()
def events(home):
    return home.add_child(instance=EventsPage(title="Events", slug="events"))


def _event(events, title="Summer rally", days=0, **fields):
    start = timezone.now() + timedelta(days=days)
    return events.add_child(
        instance=EventDetailPage(title=title, start_date=start, **fields)
    )


@pytest.fixture()
def event(events):
    return _event(events)


@pytest.fixture()
def approve(client, gallery, staff_user):
    client.force_login(staff_user)

    def approve(**fields):
        upload = PhotoUploadFactory(**fields)
        name = gallery.reverse_subpage("approve_photo", kwargs={"pk": upload.pk})
        response = client.post(gallery.url + name)
        assert response.status_code == 302
        upload.refresh_from_db()
        assert upload.is_approved
        approve.messages = [str(message) for message in get_messages(response.wsgi_request)]
        return upload.image.collection

    return approve


def _names(albums):
    albums.refresh_from_db()
    return [album.name for album in albums.get_children()]


def test_the_photo_is_in_the_album_of_the_event(client, gallery, albums, event, approve):
    album = approve(event=event, title="On the pass")

    assert (album.name, album.get_parent()) == ("Summer rally", albums)
    assert "Summer rally" in approve.messages[0]
    client.logout()
    assert "Summer rally" in client.get(gallery.url).content.decode()
    html = client.get(gallery.url, {"album": album.pk}).content.decode()
    assert "On the pass" in html


def test_the_photos_of_an_event_share_the_album(albums, event, approve):
    album = approve(event=event)
    album.name = "Rally, July"  # the staff may call it as they like
    album.save()
    event.title = "Summer rally, new date"
    event.save_revision().publish()

    assert approve(event=event) == album
    assert _names(albums) == ["Rally, July"]


def test_the_translations_of_an_event_share_the_album(albums, home, event, approve):
    italian = Locale.objects.get_or_create(language_code="it")[0]
    home.copy_for_translation(italian).save_revision().publish()
    translation = event.copy_for_translation(italian, copy_parents=True)
    translation.title = "Raduno estivo"
    translation.save_revision().publish()

    album = approve(event=translation)

    assert album.name == "Summer rally"  # in the language of the gallery
    assert approve(event=event) == album


def test_an_album_made_by_hand_is_used(albums, event, approve):
    album = albums.add_child(instance=Collection(name="Summer rally"))

    assert approve(event=event) == album


def test_two_events_with_the_same_title_have_two_albums(albums, events, approve):
    first, second = _event(events, days=-365), _event(events)

    with override("it"):  # of who approves, not of the gallery
        assert approve(event=first) != approve(event=second)

    with override("en"):
        day = date_format(timezone.localtime(second.start_date))
    assert _names(albums) == ["Summer rally", f"Summer rally ({day})"]


def test_a_photo_without_an_event_is_in_the_general_album(albums, approve):
    album = approve()

    assert (album.name, approve()) == ("Member photos", album)
    assert _names(albums) == ["Member photos"]


def test_the_gallery_does_not_name_an_event_that_is_not_public(
    client, gallery, albums, event, approve
):
    PageViewRestriction.objects.create(page=event, restriction_type="login")

    assert approve(event=event).name == "Member photos"

    client.logout()
    assert "Summer rally" not in client.get(gallery.url).content.decode()


def test_the_title_of_a_draft_translation_is_not_the_name(home, event, approve):
    italian = Locale.objects.get_or_create(language_code="it")[0]
    home.copy_for_translation(italian).save_revision().publish()
    translation = event.copy_for_translation(italian, copy_parents=True)
    translation.title = "Raduno estivo"
    translation.save_revision().publish()
    event.unpublish()

    assert approve(event=translation).name == "Raduno estivo"


def test_the_gallery_does_not_name_an_event_no_longer_online(event, approve):
    event.unpublish()

    assert approve(event=event).name == "Member photos"


def test_a_deleted_album_is_made_again(albums, event, approve):
    album = approve(event=event)
    album.delete()
    albums.refresh_from_db()

    again = approve(event=event)

    assert (again.name, again.get_parent()) == ("Summer rally", albums)


def test_an_album_outside_the_gallery_is_not_used(albums, event, approve):
    album = approve(event=event)
    album.move(Collection.get_first_root_node(), pos="sorted-child")

    again = approve(event=event)

    assert again != album and again.get_parent() == albums


def test_without_albums_the_moderator_is_told(gallery, event, approve):
    gallery.root_collection = None
    gallery.save_revision().publish()

    assert approve(event=event) == Collection.get_first_root_node()
    assert "root collection" in approve.messages[0]


def test_an_older_upload_moves_only_if_the_staff_did_not_move_it(albums, event, approve):
    mine = albums.add_child(instance=Collection(name="Best of"))
    image = ImageFactory(collection=mine)

    assert approve(event=event, file=None, image=ImageFactory()).name == "Summer rally"
    assert approve(event=event, file=None, image=image) == mine


def test_a_cover_image_is_not_a_photo_of_the_gallery(albums, event, staff_user):
    upload = PhotoUploadFactory(page=event)

    upload.approve(staff_user)

    assert upload.image.collection == Collection.get_first_root_node()
    assert _names(albums) == []
