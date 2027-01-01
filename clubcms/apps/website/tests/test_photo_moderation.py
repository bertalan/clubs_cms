"""A photo has no public URL until staff approve it."""

import io
from importlib import import_module
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.apps import apps as django_apps
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils.html import escape
from PIL import Image
from wagtail.images import get_image_model
from wagtail.models import Collection, Page, ReferenceIndex

from apps.core.images import has_gps
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    ImageFactory,
    PhotoUploadFactory,
    tagged_photo,
    translate,
)
from apps.website.models import GalleryPage, PartnerPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()


@pytest.fixture()
def gallery():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def url(gallery):
    def build(name, **kwargs):
        return gallery.url + gallery.reverse_subpage(name, kwargs=kwargs)

    return build


@pytest.fixture()
def on_commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _files(root):
    return {path for path in Path(root).rglob("*") if path.is_file()}


def _post_photo(client, url, content, name="IMG_0001.jpg", **data):
    photo = SimpleUploadedFile(name, content, content_type="image/jpeg")
    return client.post(url("upload_photo"), {"photos": [photo], **data})


# ---------------------------------------------------------------------------
# The look of the pages
# ---------------------------------------------------------------------------


def test_the_moderation_looks_like_the_rest_of_the_site(client, url):
    """It had no styles at all: small grey buttons, one against the other, at the edge."""
    PhotoUploadFactory()
    client.force_login(ClubUserFactory(is_staff=True))
    page = BeautifulSoup(client.get(url("moderation_queue")).content, "html.parser").main

    approve, reject = page.select(".container .grid form")
    assert approve.button["class"] == ["btn", "btn--primary", "btn--sm"]
    assert reject.button["class"] == ["btn", "btn--outline", "btn--sm"]
    assert reject.select_one(".form-group > [name=reason]")["class"] == ["form-input"]


@pytest.mark.parametrize("language, title", [("en", "Spring ride"), ("it", "Giro di primavera")])
def test_an_event_is_in_the_list_once(client, url, gallery, active_member, language, title):
    """With each language of the site the list had one more copy of every event."""
    ride = EventPageFactory(title="Spring ride")
    italian = translate(ride, "it")
    italian.title = "Giro di primavera"
    italian.save()
    EventPageFactory(title="Only in English")
    translate(gallery, "it")
    client.force_login(active_member)
    page = gallery if language == "en" else gallery.get_translations().get()

    form = client.get(page.url + page.specific.reverse_subpage("upload_photo")).context["form"]

    titles = sorted(event.title for event in form.fields["event"].queryset)
    assert titles == sorted([title, "Only in English"])


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


def test_upload_is_stored_clean_and_outside_the_public_media(
    client, url, active_member
):
    client.force_login(active_member)
    public_files = _files(settings.MEDIA_ROOT)

    response = _post_photo(client, url, tagged_photo(), title_prefix="Rally")

    assert response.context["success"] is True
    upload = PhotoUpload.objects.get()
    assert (upload.title, upload.image, upload.is_pending) == ("Rally - 1", None, True)
    assert "IMG_0001" not in upload.file.name
    assert Path(upload.file.path).is_relative_to(settings.PRIVATE_MEDIA_ROOT)
    with upload.file.open("rb") as photo:
        content = photo.read()
    assert not has_gps(io.BytesIO(content))
    assert b"Tagged Camera" not in content
    assert not WagtailImage.objects.exists()
    assert _files(settings.MEDIA_ROOT) == public_files


def test_damaged_photo_is_a_form_error_and_stores_nothing(client, url, active_member):
    buf = io.BytesIO()
    Image.effect_noise((200, 200), 90).save(buf, format="JPEG")
    client.force_login(active_member)

    response = client.post(
        url("upload_photo"),
        {
            "photos": [
                SimpleUploadedFile("good.jpg", tagged_photo()),
                SimpleUploadedFile("damaged.jpg", buf.getvalue()[:3000]),
            ]
        },
    )

    assert "damaged.jpg" in str(response.context["form"].errors["photos"])
    assert not PhotoUpload.objects.exists()


def test_photo_with_too_many_pixels_is_a_form_error(
    client, url, active_member, settings
):
    settings.PHOTO_MAX_PIXELS = 40 * 20 - 1
    client.force_login(active_member)

    response = _post_photo(client, url, tagged_photo())

    assert "too many pixels" in str(response.context["form"].errors["photos"])
    assert not PhotoUpload.objects.exists()


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("viewer", ["owner", "staff"])
def test_preview_for_the_owner_and_for_staff(client, url, staff_user, viewer):
    upload = PhotoUploadFactory(file__width=1200, file__height=900)
    client.force_login({"owner": upload.uploaded_by, "staff": staff_user}[viewer])

    response = client.get(url("photo_preview", pk=upload.pk))

    assert response.status_code == 200
    assert response["Content-Type"] == "image/webp"
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    with Image.open(io.BytesIO(response.content)) as img:
        assert max(img.size) == 600


@pytest.mark.parametrize("viewer", ["anonymous", "another member"])
def test_preview_is_404_for_others(client, url, active_member, viewer):
    upload = PhotoUploadFactory()
    if viewer == "another member":
        client.force_login(active_member)

    assert client.get(url("photo_preview", pk=upload.pk)).status_code == 404


@pytest.mark.parametrize(
    "state", ["approved", "rejected", "no file", "lost file", "damaged file"]
)
def test_preview_is_404_when_there_is_nothing_pending(client, url, staff_user, state):
    upload = PhotoUploadFactory(
        is_approved=state == "approved",
        rejection_reason="Blurred" if state == "rejected" else "",
        **({"file": None} if state == "no file" else {}),
    )
    if state == "lost file":
        Path(upload.file.path).unlink()
    if state == "damaged file":
        Path(upload.file.path).write_bytes(tagged_photo("PNG")[:200])
    client.force_login(staff_user)

    assert client.get(url("photo_preview", pk=upload.pk)).status_code == 404


@pytest.mark.parametrize("older", [False, True], ids=["private", "older"])
@pytest.mark.parametrize("end", ["approve", "reject", "delete"])
def test_the_preview_is_made_once_and_goes_with_the_upload(
    client, url, staff_user, on_commit, monkeypatch, older, end
):
    upload = PhotoUploadFactory(
        **({"file": None, "image": ImageFactory()} if older else {})
    )
    client.force_login(staff_user)
    private_files = _files(settings.PRIVATE_MEDIA_ROOT)
    public_files = _files(settings.MEDIA_ROOT)

    first = client.get(url("photo_preview", pk=upload.pk))
    monkeypatch.setattr("apps.website.models.uploads.photo_preview", None)
    second = client.get(url("photo_preview", pk=upload.pk))

    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    (preview,) = _files(settings.PRIVATE_MEDIA_ROOT) - private_files
    assert _files(settings.MEDIA_ROOT) == public_files

    with on_commit():
        if end == "delete":
            upload.uploaded_by.delete()
        else:
            client.post(url(f"{end}_photo", pk=upload.pk))
    assert not preview.exists()
    assert not PhotoUpload.objects.exclude(preview="").exists()


def test_pages_show_the_preview_until_the_approval(client, url, staff_user):
    pending = PhotoUploadFactory(uploaded_by=staff_user, title="Waiting")
    PhotoUploadFactory(
        uploaded_by=staff_user, title="Refused", file=None, rejection_reason="Blurred"
    )
    older = PhotoUploadFactory(uploaded_by=staff_user, file=None, image=ImageFactory())
    approved = PhotoUploadFactory(
        uploaded_by=staff_user, file=None, image=ImageFactory(), is_approved=True
    )
    client.force_login(staff_user)

    for name, titles in (
        ("moderation_queue", ["Waiting", older.title]),
        ("my_uploads", ["Waiting", "Refused", older.title, approved.title]),
    ):
        html = client.get(url(name)).content.decode()
        for upload in (pending, older):
            assert f'src="{url("photo_preview", pk=upload.pk)}"' in html
        assert all(title in html for title in titles)
    assert approved.image.get_rendition("fill-300x200").url in html
    # No public copy of a photo that waits, not even a small one.
    assert not older.image.renditions.exists()


# ---------------------------------------------------------------------------
# Approve and reject
# ---------------------------------------------------------------------------


def test_approve_creates_the_image_and_drops_the_private_file(
    client, url, staff_user, on_commit
):
    upload = PhotoUploadFactory(title="Summer rally")
    private_path = Path(upload.file.path)
    client.force_login(staff_user)

    with on_commit() as callbacks:
        response = client.post(url("approve_photo", pk=upload.pk))
        assert private_path.exists()  # only the commit deletes it

    assert callbacks
    assert response.status_code == 302
    upload.refresh_from_db()
    assert upload.is_approved and upload.approved_by == staff_user
    assert not upload.file and not private_path.exists()
    assert upload.image.title == "Summer rally"
    assert upload.image.uploaded_by_user == upload.uploaded_by
    assert upload.image.collection == Collection.get_first_root_node()
    assert Path(upload.image.file.name).name == private_path.name


def test_approve_cleans_the_public_file_of_an_older_upload(
    client, url, staff_user, on_commit
):
    image = ImageFactory(file=ContentFile(tagged_photo(), "IMG_0001.jpg"))
    upload = PhotoUploadFactory(file=None, image=image)
    client.force_login(staff_user)
    image.get_rendition("fill-300x200")
    old_paths = [
        Path(image.file.path),
        *(Path(rendition.file.path) for rendition in image.renditions.all()),
    ]
    assert len(old_paths) == 2 and all(path.exists() for path in old_paths)

    with on_commit():
        client.post(url("approve_photo", pk=upload.pk))

    upload.refresh_from_db()
    assert upload.is_approved and upload.image == image  # pages still point to it
    assert WagtailImage.objects.count() == 1
    assert not any(path.exists() for path in old_paths)
    published = upload.image
    content = Path(published.file.path).read_bytes()
    assert not has_gps(io.BytesIO(content)) and b"Tagged Camera" not in content
    assert "IMG_0001" not in published.file.name
    assert (published.width, published.height) == (20, 40)
    assert published.file_size == len(content)
    assert published.file_hash and published.file_hash != image.file_hash
    # The author did not choose yet whether the site may keep the place.
    assert upload.latitude and upload.position_confirm_by
    assert not published.renditions.exists()


@pytest.mark.parametrize(
    "older,problem", [(False, "missing"), (True, "missing"), (True, "damaged")]
)
def test_a_photo_without_a_good_file_stays_pending(
    client, url, staff_user, older, problem
):
    upload = PhotoUploadFactory(
        title="Lake", **({"file": None, "image": ImageFactory()} if older else {})
    )
    path = Path((upload.image or upload).file.path)
    if problem == "missing":
        path.unlink()
    else:
        path.write_bytes(b"not a photo")
    good = PhotoUploadFactory()
    client.force_login(staff_user)

    response = client.post(url("approve_photo", pk=upload.pk), follow=True)

    message = str(list(response.context["messages"])[0])
    assert "Lake" in message and escape(message) in response.content.decode()
    upload.refresh_from_db()
    assert upload.is_pending and upload.approved_by is None
    assert WagtailImage.objects.count() == int(older)

    response = client.post(
        url("approve_photo", pk=upload.pk), headers={"X-Requested-With": "XMLHttpRequest"}
    )
    assert response.status_code == 409
    assert (response.json()["status"], response.json()["error"]) == ("error", message)

    client.post(url("approve_photo", pk=good.pk))
    good.refresh_from_db()
    assert good.is_approved


def test_reject_keeps_the_record_and_deletes_the_file(
    client, url, staff_user, on_commit
):
    upload = PhotoUploadFactory()
    private_path = Path(upload.file.path)
    client.force_login(staff_user)

    with on_commit():
        client.post(url("reject_photo", pk=upload.pk), {"reason": "Blurred"})

    upload.refresh_from_db()
    assert upload.is_rejected and upload.rejection_reason == "Blurred"
    assert not upload.file and not private_path.exists()
    assert not WagtailImage.objects.exists()


def test_reject_deletes_the_public_image_of_an_older_upload(
    client, url, staff_user, on_commit
):
    image = ImageFactory(file=ContentFile(tagged_photo(), "IMG_0001.jpg"))
    upload = PhotoUploadFactory(file=None, image=image)
    public_paths = [
        Path(image.file.path),
        Path(image.get_rendition("fill-300x200").file.path),
    ]
    client.force_login(staff_user)

    with on_commit():
        client.post(url("reject_photo", pk=upload.pk), {"reason": "Blurred"})

    upload.refresh_from_db()
    assert upload.is_rejected and upload.image is None
    assert not WagtailImage.objects.exists()
    assert not any(path.exists() for path in public_paths)


def test_reject_keeps_an_image_used_on_the_site(client, url, staff_user, on_commit):
    image = ImageFactory(file=ContentFile(tagged_photo(), "IMG_0001.jpg"))
    upload = PhotoUploadFactory(file=None, image=image)
    page = Page.objects.get(depth=2).add_child(
        instance=PartnerPage(title="Partner", slug="partner", logo=image)
    )
    ReferenceIndex.create_or_update_for_object(page)
    client.force_login(staff_user)

    with on_commit():
        client.post(url("reject_photo", pk=upload.pk), {"reason": "Blurred"})

    upload.refresh_from_db()
    page.refresh_from_db()
    assert upload.is_rejected and page.logo == image
    assert Path(image.file.path).exists()


@pytest.mark.parametrize("route", ["approve_photo", "reject_photo"])
@pytest.mark.parametrize("state", ["approved", "rejected"])
def test_a_decision_cannot_be_changed_from_an_old_tab(
    client, url, staff_user, route, state
):
    upload = PhotoUploadFactory(
        file=None,
        is_approved=state == "approved",
        rejection_reason="Blurred" if state == "rejected" else "",
    )
    client.force_login(staff_user)

    response = client.post(url(route, pk=upload.pk), {"reason": "Changed my mind"})

    assert response.status_code == 404
    upload.refresh_from_db()
    assert upload.is_approved is (state == "approved")
    assert upload.rejection_reason == ("Blurred" if state == "rejected" else "")


# ---------------------------------------------------------------------------
# Deletion and migration
# ---------------------------------------------------------------------------


def test_moderation_queue_shows_the_name_staff_may_see(client, url, staff_user):
    member = ClubUserFactory(username="login1", first_name="Mario", last_name="Rossi")
    PhotoUploadFactory(uploaded_by=member)
    client.force_login(staff_user)

    html = client.get(url("moderation_queue")).content.decode()

    assert "Uploaded by: Mario Rossi" in html
    assert "login1" not in html


@pytest.mark.parametrize("deleted", ["upload", "user"])
def test_deleting_the_upload_deletes_the_private_file(on_commit, deleted):
    upload = PhotoUploadFactory(uploaded_by=ClubUserFactory())
    private_path = Path(upload.file.path)

    with on_commit():
        (upload if deleted == "upload" else upload.uploaded_by).delete()

    assert not PhotoUpload.objects.exists()
    assert not private_path.exists()


def test_migration_copies_the_titles_of_existing_uploads():
    migration = import_module("apps.website.migrations.0029_photoupload_private_file")
    upload = PhotoUploadFactory(title="", file=None, image=ImageFactory(title="Lake"))

    migration.copy_titles(django_apps, None)

    upload.refresh_from_db()
    assert upload.title == "Lake"
