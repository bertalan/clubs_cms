"""Where a photo was taken: kept only on request, for its author and the moderators."""

import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image
from wagtail.models import Collection, Page

from apps.core.images import has_gps
from apps.factories import ClubUserFactory, PhotoUploadFactory, tagged_photo
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db

PLACE = {"latitude": Decimal("45.5"), "longitude": Decimal("9.25")}
SHOWN = "45.50000, 9.25000"


@pytest.fixture()
def gallery():
    home = Page.objects.get(depth=2)
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def url(gallery):
    def build(name, **kwargs):
        return gallery.url + gallery.reverse_subpage(name, kwargs=kwargs)

    return build


def _place(upload):
    upload.refresh_from_db()
    return upload.latitude, upload.longitude


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


def _plain_photo():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buf, format="JPEG")
    return buf.getvalue()


def _send(client, url, *contents, **data):
    photos = [SimpleUploadedFile(f"{i}.jpg", c) for i, c in enumerate(contents)]
    return client.post(url("upload_photo"), {"photos": photos, **data})


def test_the_place_is_kept_only_on_request(client, url, active_member, caplog):
    client.force_login(active_member)
    form = client.get(url("upload_photo")).context["form"]
    assert "checked" not in str(form["keep_position"])

    _send(client, url, tagged_photo(), title_prefix="No")
    _send(client, url, _plain_photo(), tagged_photo(), title_prefix="Yes", keep_position="on")

    places = {upload.title: _place(upload) for upload in PhotoUpload.objects.all()}
    assert places == {
        "No - 1": (None, None),
        "Yes - 1": (None, None),
        "Yes - 2": (Decimal("45.5"), Decimal("9.25")),
    }
    for upload in PhotoUpload.objects.all():
        with upload.file.open("rb") as photo:
            assert not has_gps(photo)
    assert "45.5" not in caplog.text


# ---------------------------------------------------------------------------
# Who sees it
# ---------------------------------------------------------------------------


def test_the_author_and_the_moderators_see_the_place(
    client, url, active_member, staff_user
):
    PhotoUploadFactory(uploaded_by=active_member, **PLACE)

    client.force_login(active_member)
    assert SHOWN in client.get(url("my_uploads")).content.decode()
    client.force_login(staff_user)
    assert SHOWN in client.get(url("moderation_queue")).content.decode()


def test_nobody_else_sees_the_place(active_member):
    upload = PhotoUploadFactory(**PLACE)

    assert upload.position_for(active_member) == ""
    assert upload.position_for(Client().get("/").wsgi_request.user) == ""


def test_the_published_photo_does_not_tell_the_place(
    client, gallery, url, staff_user, active_member
):
    upload = PhotoUploadFactory(uploaded_by=active_member, title="Lake", **PLACE)
    client.force_login(staff_user)
    client.post(url("approve_photo", pk=upload.pk))
    root = Collection.get_first_root_node().add_child(instance=Collection(name="Albums"))
    album = root.add_child(instance=Collection(name="Rally"))
    gallery.root_collection = root
    gallery.save()
    upload.refresh_from_db()
    upload.image.collection = album
    upload.image.save()

    html = client.get(f"{gallery.url}?album={album.pk}").content.decode()

    assert "Lake" in html
    assert "45.5" not in html and "9.25" not in html
    assert "45.5" not in f"{upload} {upload.image.title} {upload.image.description}"
    assert _place(upload) == (Decimal("45.5"), Decimal("9.25"))


# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------


def test_the_author_deletes_the_place(client, url, active_member):
    upload = PhotoUploadFactory(uploaded_by=active_member, is_approved=True, **PLACE)
    client.force_login(active_member)
    target = url("photo_position", pk=upload.pk)
    assert f'action="{target}"' in client.get(url("my_uploads")).content.decode()

    assert client.get(target).status_code == 405
    assert _place(upload) != (None, None)
    response = client.post(target, {"action": "delete"}, follow=True)

    assert _place(upload) == (None, None)
    html = response.content.decode()
    assert SHOWN not in html and target not in html


@pytest.mark.parametrize("who", ["another member", "staff", "anonymous", "no token"])
def test_only_the_author_deletes_the_place(url, active_member, staff_user, who):
    upload = PhotoUploadFactory(**PLACE)
    client = Client(enforce_csrf_checks=who == "no token")
    user = {"another member": active_member, "staff": staff_user}.get(who)
    if who == "no token":
        user = upload.uploaded_by
    if user:
        client.force_login(user)

    response = client.post(url("photo_position", pk=upload.pk), {"action": "delete"})

    expected = {"anonymous": 302, "no token": 403}.get(who, 404)
    assert response.status_code == expected
    assert _place(upload) == (Decimal("45.5"), Decimal("9.25"))


def test_rejecting_the_photo_deletes_the_place(client, url, staff_user):
    upload = PhotoUploadFactory(**PLACE)
    client.force_login(staff_user)

    client.post(url("reject_photo", pk=upload.pk), {"reason": "Blurred"})

    assert _place(upload) == (None, None)


def test_deleting_the_member_deletes_the_place():
    upload = PhotoUploadFactory(uploaded_by=ClubUserFactory(), **PLACE)

    upload.uploaded_by.delete()

    assert not PhotoUpload.objects.exists()
