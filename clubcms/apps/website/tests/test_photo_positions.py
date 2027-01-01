"""Where a photo was taken: kept only on request, for its author and the moderators."""

import io
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.module_loading import import_string
from django_q.models import Schedule
from PIL import Image
from wagtail.models import Collection, Page

from apps.core.images import has_gps
from apps.factories import ClubUserFactory, PhotoUploadFactory, tagged_photo
from apps.notifications.tasks import send_daily_digest
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload
from apps.website.services_photos import ask_author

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


# ---------------------------------------------------------------------------
# Photos sent before members could choose: the author has to confirm
# ---------------------------------------------------------------------------


def _asked(author, days=90, **kwargs):
    deadline = timezone.localdate() + timedelta(days=days)
    return PhotoUploadFactory(
        uploaded_by=author, position_confirm_by=deadline, **PLACE, **kwargs
    )


def test_only_the_author_sees_a_place_to_confirm(
    client, url, active_member, staff_user
):
    upload = _asked(active_member)
    client.force_login(staff_user)
    assert SHOWN not in client.get(url("moderation_queue")).content.decode()

    client.force_login(active_member)
    html = client.get(url("my_uploads")).content.decode()
    assert SHOWN in html and 'value="keep"' in html and 'value="delete"' in html
    assert date_format(upload.position_confirm_by) in html
    action = url("photo_position", pk=upload.pk)
    # The class keeps the two buttons apart where a phone puts one under the other
    assert f'action="{action}" class="flow"' in html

    client.post(url("photo_position", pk=upload.pk), {"action": "keep"})

    assert _place(upload) == (Decimal("45.5"), Decimal("9.25"))
    assert upload.position_confirm_by is None
    html = client.get(url("my_uploads")).content.decode()
    assert SHOWN in html and 'value="keep"' not in html and 'value="delete"' in html
    client.force_login(staff_user)
    assert SHOWN in client.get(url("moderation_queue")).content.decode()


def test_the_author_refuses(client, url, active_member):
    upload = _asked(active_member)
    client.force_login(active_member)

    client.post(url("photo_position", pk=upload.pk), {"action": "delete"})

    assert _place(upload) == (None, None) and upload.position_confirm_by is None


def test_places_to_confirm_come_first(client, url, active_member):
    asked = _asked(active_member)
    PhotoUploadFactory(uploaded_by=active_member)
    client.force_login(active_member)

    assert client.get(url("my_uploads")).context["uploads"][0] == asked


def test_an_unknown_answer_changes_nothing(client, url, active_member):
    upload = _asked(active_member)
    client.force_login(active_member)

    response = client.post(url("photo_position", pk=upload.pk))

    assert response.status_code == 400
    assert _place(upload) != (None, None) and upload.position_confirm_by


@pytest.mark.parametrize("late", [0, 1])
def test_an_expired_place_is_gone_even_before_the_daily_job(
    client, url, active_member, late
):
    upload = _asked(active_member, days=-late)
    client.force_login(active_member)

    html = client.get(url("my_uploads")).content.decode()
    client.post(url("photo_position", pk=upload.pk), {"action": "keep"})

    upload.refresh_from_db()
    assert (SHOWN in html) is (late == 0)
    assert (upload.position_confirm_by is None) is (late == 0)


def test_the_emails_link_to_the_uploads_of_the_author(
    gallery, active_member, settings, mailoutbox
):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    _asked(active_member, days=90)

    ask_author(active_member)
    # The same notice in a digest
    active_member.notifications.update(status="pending")
    active_member.digest_frequency = "daily"
    active_member.save()
    send_daily_digest()

    assert len(mailoutbox) == 2
    for message in mailoutbox:
        html = message.alternatives[0].content
        assert f'href="{gallery.full_url}my-uploads/"' in html
        assert "club.examplehttp" not in html + message.body


def test_the_daily_job_deletes_only_what_expired(active_member):
    expired, today = _asked(active_member, days=-1), _asked(active_member, days=0)
    kept = PhotoUploadFactory(uploaded_by=active_member, **PLACE)

    schedule = Schedule.objects.get(name="delete-unconfirmed-photo-positions")
    assert schedule.schedule_type == Schedule.DAILY
    import_string(schedule.func)()

    assert _place(expired) == (None, None) and expired.position_confirm_by is None
    assert _place(today) == _place(kept) == (Decimal("45.5"), Decimal("9.25"))
