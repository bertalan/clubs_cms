"""Images uploaded by the staff in the admin lose their metadata, GPS position included."""

import io
from html import unescape
from pathlib import Path

import pytest
from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image
from wagtail.images import get_image_model
from wagtail.models import Collection, UploadedFile

from apps.core.images import has_gps
from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    tagged_animation,
    tagged_photo,
)
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()

NOTICE = "The place where a photo was taken is removed from the file."
REFUSED = "the place where the photo was taken cannot be removed from it"
WAYS = ["add", "multiple", "chooser", "replace"]


@pytest.fixture(autouse=True)
def staff(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))


def upload(client, way, content, name="Lake_Como.jpg", title="Lake"):
    """Send a file as one of the forms of the admin does; return the response as text."""
    photo = SimpleUploadedFile(name, content)
    data = {"title": title, "collection": Collection.get_first_root_node().pk}
    headers = {}
    if way == "add":
        url = reverse("wagtailimages:add")
        data["file"] = photo
    elif way == "multiple":
        url = reverse("wagtailimages:add_multiple")
        data["files[]"] = photo
        headers = {"X-Requested-With": "XMLHttpRequest"}
    elif way == "chooser":
        url = reverse("wagtailimages_chooser:create")
        prefix = "image-chooser-upload-"
        data = {f"{prefix}{key}": value for key, value in data.items()}
        data[f"{prefix}file"] = photo
    else:
        image = WagtailImage.objects.first() or ImageFactory()
        url = reverse("wagtailimages:edit", args=[image.pk])
        data["file"] = photo
    response = client.post(url, data, headers=headers)
    assert response.status_code in (200, 302)
    if response.headers["Content-Type"] == "application/json":
        body = response.json()
        return unescape(body.get("error_message") or str(body))
    return unescape(response.content.decode())


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize(
    "fmt,name",
    [("JPEG", "Lake_Como.jpg"), ("PNG", "Lake_Como.png"), ("WEBP", "Lake_Como.webp")],
)
def test_public_file_has_no_metadata(client, way, fmt, name):
    upload(client, way, tagged_photo(fmt), name)

    image = WagtailImage.objects.get()
    content = Path(image.file.path).read_bytes()
    assert b"GPSLatitude" not in content and not has_gps(io.BytesIO(content))
    assert b"Tagged Camera" not in content and b"tagged comment" not in content
    with Image.open(io.BytesIO(content)) as photo:
        assert photo.format == fmt
        assert photo.info["icc_profile"]
        assert photo.size == (image.width, image.height) == (20, 40)
        top = photo.convert("RGB").getpixel((10, 5))
    assert top[0] > 200 and top[2] < 60  # the right way up
    assert image.file_size == len(content)
    assert image.title == "Lake"
    # Staff files keep their name: it is useful in the address of the image.
    assert Path(image.file.name).name.startswith("Lake_Como")


@pytest.mark.parametrize("way", WAYS)
def test_nobody_is_asked_about_the_position(client, way):
    upload(client, way, tagged_photo())

    assert WagtailImage.objects.exists()
    assert not PhotoUpload.objects.exists() and not mail.outbox


@pytest.mark.parametrize("way", WAYS)
def test_large_file_on_disk_is_cleaned_too(client, settings, way):
    settings.FILE_UPLOAD_HANDLERS = [
        "django.core.files.uploadhandler.TemporaryFileUploadHandler"
    ]

    upload(client, way, tagged_photo())

    path = Path(WagtailImage.objects.get().file.path)
    assert not has_gps(io.BytesIO(path.read_bytes()))
    assert path.stat().st_mode & 0o777 == 0o644  # the web server reads it


def test_file_replaced_by_the_staff_is_deleted(client):
    image = ImageFactory(file=ContentFile(tagged_photo(), "old.jpg"))
    old = Path(image.file.path)

    upload(client, "replace", tagged_photo())

    image.refresh_from_db()
    assert Path(image.file.path) != old and not old.exists()


def test_edit_without_a_new_file_keeps_the_file(client):
    image = ImageFactory()
    before = (image.file.name, Path(image.file.path).read_bytes())

    client.post(
        reverse("wagtailimages:edit", args=[image.pk]),
        {"title": "New title", "collection": image.collection_id},
    )

    image.refresh_from_db()
    assert image.title == "New title"
    assert (image.file.name, Path(image.file.path).read_bytes()) == before


def test_file_that_waits_for_a_valid_title_is_clean(client):
    """Wagtail puts it in the public folder before it becomes an image."""
    upload(client, "multiple", tagged_photo(), title="x" * 300)

    assert not WagtailImage.objects.exists()
    with UploadedFile.objects.get().file.open("rb") as photo:
        assert not has_gps(photo)


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize(
    "content,name",
    [
        (tagged_photo()[:-40], "damaged.jpg"),
        (tagged_animation("GIF")[:40], "damaged.gif"),
    ],
    ids=["jpeg", "gif"],
)
def test_file_that_cannot_be_cleaned_is_refused(client, way, content, name):
    if way == "replace":
        ImageFactory()
    before = list(WagtailImage.objects.values_list("file", flat=True))

    assert REFUSED in upload(client, way, content, name)

    assert list(WagtailImage.objects.values_list("file", flat=True)) == before
    assert not UploadedFile.objects.exists()


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "GIF", "AVIF"])
def test_animation_is_kept_without_metadata(client, way, fmt):
    upload(client, way, tagged_animation(fmt), f"wave.{fmt.lower()}")

    image = WagtailImage.objects.get()
    content = Path(image.file.path).read_bytes()
    assert b"GPSLatitude" not in content and b"Tagged Camera" not in content
    assert b"tagged comment" not in content and not has_gps(io.BytesIO(content))
    with Image.open(io.BytesIO(content)) as photo:
        assert (photo.format, photo.n_frames) == (fmt, 3)
        durations = []
        for number in range(photo.n_frames):
            photo.seek(number)
            photo.load()
            durations.append(photo.info["duration"])
    assert durations == [100, 200, 300]


@pytest.mark.parametrize("way", WAYS)
def test_avif_photo_is_kept_without_metadata(client, way):
    upload(client, way, tagged_photo("AVIF"), "Lake_Como.avif")

    content = Path(WagtailImage.objects.get().file.path).read_bytes()
    assert b"GPSLatitude" not in content and b"Tagged Camera" not in content
    with Image.open(io.BytesIO(content)) as photo:
        assert photo.format == "AVIF" and photo.info["icc_profile"]


@pytest.mark.parametrize(
    "fmt,shown", [("PNG", "PNG"), ("WEBP", "WEBP"), ("GIF", "PNG"), ("AVIF", "WEBP")]
)
def test_the_pages_can_show_every_animation(client, fmt, shown):
    upload(client, "add", tagged_animation(fmt), f"wave.{fmt.lower()}")

    rendition = WagtailImage.objects.get().get_rendition("fill-10x10")

    with Image.open(rendition.file.path) as copy:
        assert (copy.format, copy.size) == (shown, (10, 10))


def test_an_avif_photo_is_shown_the_right_way_up(client):
    upload(client, "add", tagged_photo("AVIF"), "Lake_Como.avif")

    rendition = WagtailImage.objects.get().get_rendition("max-40x40")

    with Image.open(rendition.file.path) as copy:
        assert copy.size == (20, 40)
        assert copy.convert("RGB").getpixel((10, 5))[0] > 200


def test_file_name_in_an_error_is_not_html(client, settings):
    """The page for many files puts the error in the page as HTML."""
    settings.PHOTO_MAX_PIXELS = 100

    error = upload(client, "multiple", tagged_photo(), "<img src=x onerror=a()>.jpg")

    assert "too many pixels" in error and "<" not in error


def test_staff_are_told_where_they_upload(client):
    image = ImageFactory()
    pages = [
        reverse("wagtailimages:add"),
        reverse("wagtailimages:add_multiple"),
        reverse("wagtailimages_chooser:choose"),
        reverse("wagtailimages:edit", args=[image.pk]),
    ]

    for url in pages:
        response = client.get(url)
        is_json = response.headers["Content-Type"] == "application/json"
        html = response.json()["html"] if is_json else response.content.decode()
        assert NOTICE in html, url
        assert "AVIF" in html, url
