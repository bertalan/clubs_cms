"""The files that visitors send to a demo site: small ones, and not many."""

import io
import os
import tempfile
import time
from collections import namedtuple
from datetime import timedelta
from pathlib import Path

import pytest
from django.core import checks
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from PIL import ExifTags, Image
from wagtail.documents.models import Document
from wagtail.images import get_image_model
from wagtail.models import Collection, Site

from apps.core import image_metadata, images
from apps.core.demo import automatic, reload, uploads, wipe
from apps.core.storage import PrivateMediaStorage
from apps.factories import ClubUserFactory, tagged_animation, tagged_photo
from apps.members.models import MembersAreaPage
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

from .test_reload_demo import demo_site, no_backup, queue  # noqa: F401

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()
Disk = namedtuple("Disk", "total used free")
GB = 1024 * uploads.MB
PLENTY = Disk(100 * GB, 50 * GB, 50 * GB)


@pytest.fixture()
def folders(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    return tmp_path


@pytest.fixture()
def demo(settings, folders, monkeypatch):
    """The settings of a demo site. A temporary file with a name is an error."""
    settings.DEMO_SITE = True
    settings.FILE_UPLOAD_HANDLERS = ["apps.core.demo.uploads.DemoUploadHandler"]
    settings.WAGTAILIMAGES_MAX_UPLOAD_SIZE = settings.DEMO_PHOTO_MAX_MB * uploads.MB
    settings.WAGTAILDOCS_DOCUMENT_FORM_BASE = "apps.core.demo.forms.DocumentForm"
    monkeypatch.setattr(uploads.shutil, "disk_usage", lambda folder: PLENTY)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", None)
    monkeypatch.setattr(images, "NamedTemporaryFile", None)
    monkeypatch.setattr(
        automatic, "next_run", lambda: timezone.now() + timedelta(minutes=11, seconds=30)
    )
    return settings


@pytest.fixture()
def gallery():
    home = Site.objects.get(is_default_site=True).root_page
    page = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))
    return page.url + page.reverse_subpage("upload_photo")


@pytest.fixture()
def member(client, active_member):
    client.force_login(active_member)
    return client


@pytest.fixture()
def staff(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


def picture(width, height, fmt="JPEG", noise=False, **options):
    """Noise makes a large file: no format can compress it."""
    img = Image.new("RGB", (width, height), "navy")
    if noise:
        img = Image.merge("RGB", [Image.effect_noise((width, height), 90) for _ in range(3)])
    buf = io.BytesIO()
    img.save(buf, format=fmt, **options)
    return buf.getvalue()


def send(client, url, *contents, name="photo.jpg", **data):
    photos = [SimpleUploadedFile(name, content) for content in contents]
    return client.post(url, {"photos": photos, **data})


def add_to_admin(client, kind, content, name):
    data = {"title": "New", "collection": Collection.get_first_root_node().pk}
    data["file"] = SimpleUploadedFile(name, content)
    return client.post(reverse(f"wagtail{kind}:add"), data)


def on_disk(folders):
    return [path for path in folders.rglob("*") if path.is_file()]


def fill(folders, size):
    """Files of the visitors that are already there."""
    path = folders / "media" / "documents" / "old.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as file:
        file.truncate(int(size))


def stored():
    """The size in pixels of the only photo that a member sent."""
    with PhotoUpload.objects.get().file.open() as file, Image.open(file) as img:
        return img.size


# ── Photos become smaller ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "size, kept",
    [
        ((4000, 3000), (1440, 1080)),
        ((3000, 4000), (1080, 1440)),
        ((4000, 1500), (1920, 720)),
        ((1920, 1080), (1920, 1080)),
        ((1081, 1080), (1081, 1080)),
        ((1081, 1081), (1080, 1080)),
        ((640, 480), (640, 480)),
    ],
)
def test_only_a_small_copy_of_a_photo_stays(demo, folders, member, gallery, size, kept):
    response = send(member, gallery, picture(*size))

    assert stored() == kept
    assert "Upload Successful" in response.text
    # Said only when it is true
    assert ("made your photo smaller" in response.text) == (size != kept)
    files = on_disk(folders)
    assert [path.parent.name for path in files] == ["photo_uploads"]


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "AVIF", "GIF"])
def test_every_format_becomes_smaller(demo, folders, member, gallery, fmt):
    send(member, gallery, picture(2400, 1600, fmt), name=f"photo.{fmt.lower()}")

    assert stored() == (1620, 1080)


@pytest.mark.parametrize("fmt, max_mb", [("JPEG", 1), ("PNG", 2), ("WEBP", 1)])
def test_a_heavy_photo_loses_quality_to_fit(demo, folders, member, gallery, fmt, max_mb):
    demo.DEMO_UPLOAD_MAX_MB = max_mb
    options = {"quality": 100} if fmt != "PNG" else {}
    content = picture(1920, 1080, fmt, noise=True, **options)
    assert 2 * uploads.MB < len(content) < 8 * uploads.MB

    response = send(member, gallery, content)

    assert stored() == (1920, 1080)
    assert PhotoUpload.objects.get().file.size <= max_mb * uploads.MB
    assert "made your photo smaller" in response.text


def test_a_photo_that_still_does_not_fit_is_refused(demo, folders, member, gallery, monkeypatch):
    monkeypatch.setattr(uploads, "_max_bytes", lambda: 2000)

    response = send(member, gallery, picture(1600, 1000, noise=True))

    assert "is too large, also after this site made it smaller" in response.text
    assert not PhotoUpload.objects.exists() and not on_disk(folders)


def test_the_orientation_and_the_consent_for_the_position_still_work(
    demo, folders, member, gallery
):
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif.get_ifd(ExifTags.IFD.GPSInfo).update({
        ExifTags.GPS.GPSLatitudeRef: "N", ExifTags.GPS.GPSLatitude: (45.0, 30.0, 0.0),
        ExifTags.GPS.GPSLongitudeRef: "E", ExifTags.GPS.GPSLongitude: (9.0, 15.0, 0.0),
    })
    content = picture(4000, 3000, exif=exif)

    send(member, gallery, content, title_prefix="Yes", keep_position="on")
    send(member, gallery, content, title_prefix="No")

    yes, no = PhotoUpload.objects.order_by("-title")
    assert (yes.latitude, yes.longitude) == (45.5, 9.25)
    assert (no.latitude, no.longitude) == (None, None)
    for photo in (yes, no):
        with photo.file.open() as file, Image.open(file) as img:
            assert img.size == (1080, 1440) and not img.getexif()


@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "GIF", "AVIF"])
def test_a_small_animation_still_moves(demo, folders, member, gallery, fmt):
    send(member, gallery, tagged_animation(fmt))

    with PhotoUpload.objects.get().file.open() as file, Image.open(file) as img:
        assert img.n_frames == 3


def test_a_large_animation_is_refused_and_not_stopped(demo, folders, member, gallery):
    response = send(member, gallery, tagged_animation("GIF", size=(2000, 1000)))

    assert "The animation &#x27;photo.jpg&#x27; is too large" in response.text
    assert "2 MB and 1920 x 1080 pixels" in response.text
    assert not PhotoUpload.objects.exists() and not on_disk(folders)


def test_nothing_stays_of_a_damaged_photo(demo, folders, member, gallery):
    content = picture(3000, 2000, noise=True, quality=60)

    response = send(member, gallery, content[: len(content) // 2])

    assert "is not an allowed format" in response.text
    assert not PhotoUpload.objects.exists() and not on_disk(folders)


@pytest.mark.parametrize("url_name", ["add", "add_multiple"])
def test_the_photos_of_the_admin_become_smaller_too(demo, folders, staff, url_name):
    file = SimpleUploadedFile("lake.jpg", picture(4000, 3000))
    data = {"title": "Lake", "collection": Collection.get_first_root_node().pk}
    data["file" if url_name == "add" else "files[]"] = file

    staff.post(
        reverse(f"wagtailimages:{url_name}"), data, headers={"X-Requested-With": "XMLHttpRequest"}
    )

    image = WagtailImage.objects.get(title="Lake")
    assert (image.width, image.height) == (1440, 1080)
    assert image.file_size == image.file.size == Path(image.file.path).stat().st_size
    assert "made your photo smaller" in staff.get(reverse("wagtailimages:index")).text


def test_a_picture_that_no_form_checks_becomes_smaller_at_the_storage(demo, folders):
    with uploads.visit(RequestFactory().get("/")):
        name = default_storage.save("avatar_images/me.jpg", ContentFile(picture(3000, 3000)))

    with default_storage.open(name) as file, Image.open(file) as img:
        assert img.size == (1080, 1080)


# ── How large, how many ────────────────────────────────────────────────────


@pytest.mark.parametrize("extra, is_kept", [(0, True), (1, False)])
def test_a_document_can_have_two_mb(demo, folders, staff, extra, is_kept):
    content = b"a" * (2 * uploads.MB + extra)

    response = add_to_admin(staff, "docs", content, "rules.txt")

    assert Document.objects.exists() == is_kept == bool(on_disk(folders))
    if not is_kept:
        assert response.status_code == 200
        assert "a file that is not a photo can be up to 2 MB" in response.text


@pytest.mark.parametrize("extra, is_kept", [(0, True), (1, False)])
def test_a_photo_can_arrive_with_eight_mb(demo, folders, member, gallery, extra, is_kept):
    content = picture(3000, 2000)
    content += b"\0" * (8 * uploads.MB + extra - len(content))

    response = send(member, gallery, content)

    assert PhotoUpload.objects.exists() == is_kept
    assert ("a photo can be up to 8 MB" in response.text) != is_kept


def test_the_profile_photo_has_the_same_limits(demo, folders, member, active_member):
    home = Site.objects.get(is_default_site=True).root_page
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    url = area.url + area.reverse_subpage("profile")
    heavy = picture(3000, 2000) + b"\0" * (8 * uploads.MB)

    def send_photo(content):
        photo = SimpleUploadedFile("me.jpg", content)
        response = member.post(url, {"country": "IT", "new_photo": photo}, follow=True)
        active_member.refresh_from_db()
        return response.text

    assert "a photo can be up to 8 MB" in send_photo(heavy)
    assert active_member.photo is None and not on_disk(folders)

    assert "made your photo smaller" in send_photo(picture(4000, 3000))
    assert (active_member.photo.width, active_member.photo.height) == (1440, 1080)
    # It counts among the files of the visitors, which the next reload deletes.
    assert uploads.used() == sum(path.stat().st_size for path in on_disk(folders))


def test_two_photos_at_a_time(demo, folders, member, gallery):
    content = picture(40, 30)

    response = send(member, gallery, content, content, content)
    assert "you can send 2 files at a time" in response.text
    assert not PhotoUpload.objects.exists() and not on_disk(folders)

    send(member, gallery, content, content)
    assert PhotoUpload.objects.count() == 2


def test_an_error_does_not_carry_code_into_the_admin(demo, folders, staff):
    file = SimpleUploadedFile("<img src=x onerror=alert()>.jpg", b"\xff\xd8\xff" + b"a" * 9 * uploads.MB)

    response = staff.post(reverse("wagtailimages:add_multiple"), {"files[]": file})

    assert "too large" in response.json()["error_message"]
    assert "<" not in response.json()["error_message"]


# ── The total ──────────────────────────────────────────────────────────────


def test_the_total_of_the_site(demo, folders, member, gallery):
    fill(folders, 50 * uploads.MB - uploads.SMALLER_COPIES - 5000)
    response = send(member, gallery, picture(1000, 700, noise=True))
    assert "can keep 50 MB of files in all" in response.text
    assert "Everything is deleted in 12 minutes: try again then." in response.text
    assert not PhotoUpload.objects.exists() and len(on_disk(folders)) == 1

    send(member, gallery, picture(40, 30))
    assert PhotoUpload.objects.count() == 1


def test_without_a_promise_for_the_next_reload(demo, folders, member, gallery, monkeypatch):
    monkeypatch.setattr(automatic, "next_run", lambda: None)
    fill(folders, 50 * uploads.MB)

    response = send(member, gallery, picture(40, 30))

    assert "Try again after the next reload of the demo." in response.text


@pytest.mark.parametrize(
    "disk, is_kept",
    [
        (Disk(100 * GB, 0, 10 * GB), True),
        (Disk(100 * GB, 0, 10 * GB - 1), False),
        (Disk(5 * GB, 0, GB), True),
        (Disk(5 * GB, 0, GB - 1), False),
    ],
)
def test_the_free_disk(demo, folders, member, gallery, monkeypatch, disk, is_kept):
    monkeypatch.setattr(uploads.shutil, "disk_usage", lambda folder: disk)

    response = send(member, gallery, picture(40, 30))

    assert PhotoUpload.objects.exists() == is_kept
    assert ("disk of this demo site is almost full" in response.text) != is_kept


def test_two_files_that_arrive_together(demo, folders, monkeypatch, in_threads):
    fill(folders, 49 * uploads.MB)
    check_room = uploads.check_room

    def slow_check(size):
        check_room(size)
        time.sleep(0.3)  # the other one looks for room in the meantime

    monkeypatch.setattr(uploads, "check_room", slow_check)

    def save():
        with uploads.visit(RequestFactory().get("/")):
            try:
                return PrivateMediaStorage().save("photo_uploads/a", ContentFile(b"a" * 700_000))
            except uploads.UploadRefused as refusal:
                return refusal.code

    results = in_threads(save, save)

    assert "no_room" in results and "photo_uploads/a" in results
    assert len(on_disk(folders)) == 2


def test_what_finds_no_room_at_the_end_is_not_half_saved(
    demo, folders, member, gallery, monkeypatch
):
    calls = []

    def room_for_one(size):
        calls.append(size)
        if len(calls) > 3:  # the two files that arrive, then the first is stored
            raise uploads.UploadRefused("No room")

    monkeypatch.setattr(uploads, "check_room", room_for_one)

    response = send(member, gallery, picture(40, 30), picture(50, 30))

    assert response.status_code == 413
    assert "No room" in response.text and "Nothing was saved" in response.text
    assert not PhotoUpload.objects.exists() and not on_disk(folders)


def test_the_photos_of_the_demo_do_not_count(demo, folders, client):
    key = next(iter(wipe.DESCRIPTIONS))
    content = wipe.photo_path(key).read_bytes()
    image = WagtailImage.objects.create(
        title=f"Demo: {key}", file=ContentFile(content, "demo_1a2b3c4d.jpg"), width=1, height=1
    )
    image.get_rendition("width-100")
    assert uploads.used() == 0

    # Their smaller copies always find room, also the cropped ones and many at a time.
    fill(folders, 50 * uploads.MB)
    with uploads.visit(RequestFactory().get("/")):
        image.get_rendition("fill-80x80")
        image.get_renditions("width-120", "fill-90x90")
    assert uploads.used() == 50 * uploads.MB


def test_a_copy_without_room_leaves_the_page_without_the_picture(demo, folders, rf):
    from django.template import Context, Template

    image = WagtailImage.objects.create(
        title="Mine", file=ContentFile(picture(400, 300), "demo_1a2b3c4d.jpg"), width=1, height=1
    )
    fill(folders, 50 * uploads.MB)

    with uploads.visit(rf.get("/")):
        page = Template("{% load wagtailimages_tags %}{% image image fill-80x80 %}")
        html = page.render(Context({"image": image}))

    assert "not-found" in html and not image.renditions.exists()


# ── Who has no limits ──────────────────────────────────────────────────────


def test_the_work_of_the_site_has_no_limits(demo, folders):
    fill(folders, 60 * uploads.MB)

    name = default_storage.save("documents/large.bin", ContentFile(b"a" * 3 * uploads.MB))

    assert default_storage.size(name) == 3 * uploads.MB


def test_other_sites_do_not_change(settings, folders, member, gallery):
    content = picture(2400, 1600)

    response = send(member, gallery, content, content, content)

    assert PhotoUpload.objects.count() == 3
    with PhotoUpload.objects.first().file.open() as file, Image.open(file) as img:
        assert img.size == (2400, 1600)
    assert "demo" not in response.text.lower()
    assert "Select up to 20 images" in response.text


# ── What the site says ─────────────────────────────────────────────────────


def test_the_limits_are_next_to_the_field(demo, folders, member, gallery):
    html = member.get(gallery).text

    assert "At most 2 photos at a time" in html
    assert "photos can be up to 8 MB" in html and "at most 1920 x 1080 pixels" in html
    assert "20 images" not in html


@pytest.mark.parametrize(
    "url_name, text",
    [
        ("wagtailimages:add", "photos can be up to 8 MB"),
        ("wagtailimages:add_multiple", "photos can be up to 8 MB"),
        ("wagtaildocs:add", "a file can be up to 2 MB"),
        ("wagtaildocs:add_multiple", "a file can be up to 2 MB"),
        ("wagtailadmin_home", "take 1.5 of 50 MB"),
    ],
)
def test_the_admin_shows_the_limits(demo, folders, staff, url_name, text):
    fill(folders, 1.5 * uploads.MB)

    assert text in staff.get(reverse(url_name)).text


@pytest.mark.parametrize(
    "name, value",
    [("DEMO_UPLOAD_MAX_MB", 0), ("DEMO_UPLOAD_TOTAL_MB", 1), ("DEMO_PHOTO_WIDTH", 1000)],
)
def test_values_without_sense_stop_the_site(settings, name, value):
    assert "core.E006" not in [error.id for error in checks.run_checks()]

    setattr(settings, name, value)

    assert "core.E006" in [error.id for error in checks.run_checks()]


def test_the_message_is_there_once(demo, folders, member, gallery):
    response = send(member, gallery, picture(2400, 1600), picture(2400, 1600))

    assert response.text.count("made your photo smaller") == 1


def test_a_photo_that_waits_for_an_answer_is_small(
    demo, folders, member, gallery, monkeypatch
):
    monkeypatch.setattr(image_metadata, "MAX_PICTURES", 2)

    response = send(member, gallery, tagged_animation("PNG", size=(2400, 1600)))

    assert "only its first picture is used" in response.text
    [path] = on_disk(folders)
    assert path.parent.name == "held_photos"
    with Image.open(path) as img:
        assert img.size == (1620, 1080)


# ── The whole way ──────────────────────────────────────────────────────────


def test_a_reload_leaves_only_the_files_of_the_demo(
    demo, folders, client, active_member, demo_site, gallery, no_backup  # noqa: F811
):
    (folders / "private" / "backups").mkdir(parents=True)
    (folders / "media").mkdir()
    (folders / "media" / ".gitkeep").touch()
    client.force_login(active_member)
    send(client, gallery, picture(2400, 1600))
    send(client, gallery, tagged_animation("PNG", size=(1900, 1000)))
    owner = ClubUserFactory(username="demo_owner", is_staff=True, is_superuser=True)
    client.force_login(owner)
    add_to_admin(client, "docs", b"a" * 1000, "rules.txt")
    add_to_admin(client, "images", picture(300, 200), "lake.jpg")
    WagtailImage.objects.get(title="New").get_rendition("fill-80x80")
    assert {path.parent.name for path in on_disk(folders)} == {
        "media", "photo_uploads", "documents", "original_images", "images"
    }
    assert uploads.used() > 0
    # The clock of a new container can go back by half a second, and a reload leaves the
    # files that look newer than itself.
    for path in on_disk(folders):
        os.utime(path, (time.time() - 60,) * 2)

    assert reload.run(*queue(owner)) == reload.State.DONE

    photos = {Path(path) for path in wipe.kept_files()}
    assert len(photos) == len(wipe.DESCRIPTIONS)
    assert set(on_disk(folders)) == photos | {folders / "media" / ".gitkeep"}
    assert uploads.used() == 0
    left = {path.relative_to(folders).as_posix() for path in folders.rglob("*") if path.is_dir()}
    assert left == {"media", "media/original_images", "private", "private/backups"}
