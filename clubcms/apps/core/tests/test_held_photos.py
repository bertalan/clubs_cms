"""In the admin, a photo that would lose something waits for the answer of the person."""

import io
import os
import re
from datetime import timedelta
from html import unescape
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from wagtail.images import get_image_model
from wagtail.models import Collection, UploadedFile

from apps.core import image_metadata
from apps.core.held_photos import HeldPhoto, delete_old_held_photos
from apps.factories import ClubUserFactory, ImageFactory, tagged_animation, tagged_photo

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()
WAYS = ["add", "multiple", "chooser", "replace"]
QUESTION = "only its first picture is used"


@pytest.fixture(autouse=True)
def small_limit(monkeypatch):
    """The test animations have three pictures: one too many."""
    monkeypatch.setattr(image_metadata, "MAX_PICTURES", 2)


@pytest.fixture(autouse=True)
def private_folder(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path


@pytest.fixture(autouse=True)
def staff(client):
    user = ClubUserFactory(is_staff=True, is_superuser=True)
    client.force_login(user)
    return user


def _files(root):
    return {path for path in Path(root).rglob("*") if path.is_file()}


def _held_files():
    return _files(Path(django_settings.PRIVATE_MEDIA_ROOT) / "held_photos")


def _send(client, way, image=None, content=None, name="wave.webp", **answer):
    """Send a file, or the answer about the one on hold, as the admin does."""
    data = {"title": "Wave", "collection": Collection.get_first_root_node().pk, **answer}
    headers, prefix = {}, ""
    if way == "add":
        url = reverse("wagtailimages:add")
    elif way == "multiple":
        url = reverse("wagtailimages:add_multiple")
        headers = {"X-Requested-With": "XMLHttpRequest"}
    elif way == "chooser":
        url, prefix = reverse("wagtailimages_chooser:create"), "image-chooser-upload-"
    else:
        url = reverse("wagtailimages:edit", args=[image.pk])
    data = {f"{prefix}{key}": value for key, value in data.items()}
    if content:
        field = "files[]" if way == "multiple" else f"{prefix}file"
        data[field] = SimpleUploadedFile(name, content)
    response = client.post(url, data, headers=headers)
    assert response.status_code in (200, 302)
    if response.headers["Content-Type"].startswith("application/json"):
        body = response.json()
        fragments = ("error_message", "htmlFragment", "form")
        return "".join(str(body.get(key) or "") for key in fragments), body
    return response.content.decode(), {}


def _token(html):
    (token,) = re.findall(r'name="[\w-]*file-held" value="([^"]+)"', html)
    return unescape(token)


@pytest.fixture()
def image():
    return ImageFactory()


@pytest.mark.parametrize("way", WAYS)
def test_nothing_is_stored_as_an_image_before_the_answer(client, way, image):
    before = list(WagtailImage.objects.values_list("pk", "file"))
    public = _files(django_settings.MEDIA_ROOT)

    html, _body = _send(client, way, image, tagged_animation("WEBP"))

    assert QUESTION in html and "wave.webp" in html
    assert html.count('type="radio"') == 2 and "checked" not in html.split("wave.webp")[1]
    assert list(WagtailImage.objects.values_list("pk", "file")) == before
    new = _files(django_settings.MEDIA_ROOT) - public  # previews of the old image
    assert not [path for path in new if path.name.startswith("wave")]
    assert not UploadedFile.objects.exists()
    (held,) = _held_files()
    assert b"GPSLatitude" not in held.read_bytes()
    assert b"Tagged Camera" not in held.read_bytes()


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "GIF", "AVIF"])
def test_going_on_uses_the_first_picture(client, way, fmt, image):
    name = f"wave.{fmt.lower()}"
    html, _body = _send(client, way, image, tagged_animation(fmt), name)

    _send(client, way, image, **{"file-held": _token(html), "file-choice-0": "go"})

    new = image if way == "replace" else WagtailImage.objects.exclude(pk=image.pk).get()
    new.refresh_from_db()
    content = Path(new.file.path).read_bytes()
    with Image.open(io.BytesIO(content)) as photo:
        assert (photo.format, getattr(photo, "n_frames", 1)) == (fmt, 1)
        assert photo.convert("RGB").getpixel((20, 10))[0] > 200
    assert b"GPSLatitude" not in content and b"Tagged Camera" not in content
    assert (new.title, new.file_size) == ("Wave", len(content))
    assert Path(new.file.name).name.startswith("wave")
    if way != "replace":
        assert new.uploaded_by_user is not None


@pytest.mark.parametrize("way", WAYS)
def test_stopping_uploads_nothing(client, way, image):
    before = Path(image.file.path)
    html, _body = _send(client, way, image, tagged_animation("WEBP"))

    _send(client, way, image, **{"file-held": _token(html), "file-choice-0": "stop"})

    image.refresh_from_db()
    assert WagtailImage.objects.count() == 1
    assert Path(image.file.path) == before and before.exists()


@pytest.mark.parametrize("way", WAYS)
def test_without_an_answer_the_question_comes_back(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))

    again, _body = _send(client, way, image, **{"file-held": _token(html)})

    assert QUESTION in again and _token(again)
    assert WagtailImage.objects.count() == 1


@pytest.mark.parametrize("way", WAYS)
def test_a_photo_that_waited_too_long_has_to_be_chosen_again(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))
    for path in _held_files():
        path.unlink()

    again, _body = _send(
        client, way, image, **{"file-held": _token(html), "file-choice-0": "go"}
    )

    assert "Choose it again" in again
    assert WagtailImage.objects.count() == 1


@pytest.mark.parametrize("way", WAYS)
def test_a_changed_reference_is_refused(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))
    token = _token(html)

    again, _body = _send(
        client, way, image, **{"file-held": "x" + token, "file-choice-0": "go"}
    )

    assert "Choose it again" in again
    assert WagtailImage.objects.count() == 1


@pytest.mark.parametrize("way", ["add", "chooser", "replace"])
def test_a_new_file_takes_the_place_of_the_one_on_hold(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))

    _send(client, way, image, tagged_photo("PNG"), "photo.png", **{"file-held": _token(html)})

    assert WagtailImage.objects.filter(file__contains="photo").count() == 1


def test_an_error_in_another_field_keeps_the_photo_on_hold(client):
    html, _body = _send(client, "add", content=tagged_animation("WEBP"))
    answer = {"file-held": _token(html), "file-choice-0": "go"}

    again, _body = _send(client, "add", title="", **answer)
    assert not WagtailImage.objects.exists()
    assert _token(again) and re.search(r'value="go"[^>]*checked', again)

    _send(client, "add", **answer)
    assert WagtailImage.objects.count() == 1


def test_the_file_name_is_not_html(client):
    name = "<img src=x onerror=a()>.webp"

    html, _body = _send(client, "multiple", content=tagged_animation("WEBP"), name=name)

    assert QUESTION in html and "<img src=x" not in html


def test_several_files_have_different_ids(client):
    """All the answers of the page for several files are in the same document."""
    pages = [
        _send(client, "multiple", content=tagged_animation("WEBP"))[0] for _ in range(2)
    ]

    ids = [set(re.findall(r'\bid="([^"]+)"', html)) for html in pages]
    assert ids[0] and not ids[0] & ids[1]


def test_the_page_for_several_files_says_that_the_file_was_not_uploaded(client):
    html, body = _send(client, "multiple", content=tagged_animation("WEBP"))
    assert body["success"] is False
    answer = {"file-held": _token(html), "file-choice-0": "stop"}

    _html, body = _send(client, "multiple", **answer)

    assert body["success"] is False and "The file was not uploaded." in body["form"]
    assert "<form" not in body["form"]


def test_only_who_may_add_images_can_answer(client):
    html, _body = _send(client, "multiple", content=tagged_animation("WEBP"))
    client.force_login(ClubUserFactory())

    response = client.post(
        reverse("wagtailimages:add_multiple"),
        {"file-held": _token(html), "file-choice-0": "go", "title": "Wave"},
    )

    assert response.status_code in (302, 403)
    assert not WagtailImage.objects.exists()


@pytest.mark.parametrize("way", WAYS)
def test_only_the_person_who_sent_the_photo_can_use_it(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    for choice in ("go", "stop"):
        _send(client, way, image, **{"file-held": _token(html), "file-choice-0": choice})

    assert WagtailImage.objects.count() == 1
    assert len(_held_files()) == 1


# ---------------------------------------------------------------------------
# The private folder
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["go", "stop"])
@pytest.mark.parametrize("way", WAYS)
def test_the_file_is_deleted_as_soon_as_it_has_an_answer(client, way, image, choice):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))
    answer = {"file-held": _token(html), "file-choice-0": choice}
    assert len(_held_files()) == 1

    _send(client, way, image, **answer)

    assert not _held_files()
    images = WagtailImage.objects.count()
    _send(client, way, image, **answer)
    assert WagtailImage.objects.count() == images


@pytest.mark.parametrize("way", ["add", "chooser", "replace"])
def test_a_new_file_deletes_the_one_on_hold(client, way, image):
    html, _body = _send(client, way, image, tagged_animation("WEBP"))

    _send(client, way, image, tagged_photo("PNG"), "photo.png", **{"file-held": _token(html)})

    assert not _held_files()


def test_the_daily_job_deletes_what_nobody_answered():
    old, new = (
        HeldPhoto.store(SimpleUploadedFile(f"{n}.png", tagged_photo("PNG")), "a.png")
        for n in range(2)
    )
    root = Path(django_settings.PRIVATE_MEDIA_ROOT)
    before = (timezone.now() - timedelta(days=1, minutes=1)).timestamp()
    os.utime(root / old.path, (before, before))

    delete_old_held_photos()

    assert not (root / old.path).exists()
    assert (root / new.path).exists()


def test_the_daily_job_runs_without_a_folder(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "nothing"

    delete_old_held_photos()
