"""Members decide about a photo that the site cannot keep whole, before it is sent."""

import io
import re
from decimal import Decimal
from html import unescape
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from wagtail.models import Page

from apps.core import image_metadata
from apps.core.models import ContributionsPage
from apps.factories import tagged_animation, tagged_photo
from apps.website.models import GalleryPage, NewsIndexPage, NewsPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db

QUESTION = "only its first picture is used"
PLACE = (Decimal("45.5"), Decimal("9.25"))


@pytest.fixture(autouse=True)
def private_folder(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path


@pytest.fixture()
def small_limit(monkeypatch):
    """The test animations have three pictures: one too many."""
    monkeypatch.setattr(image_metadata, "MAX_PICTURES", 2)


@pytest.fixture()
def url():
    home = Page.objects.get(depth=2)
    gallery = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))
    return gallery.url + gallery.reverse_subpage("upload_photo")


def _send(client, url, *files, **data):
    photos = [SimpleUploadedFile(name, content) for name, content in files]
    return client.post(url, {"photos": photos, **data})


def _tokens(response, name="photos"):
    html = response.content.decode()
    return [unescape(t) for t in re.findall(rf'name="{name}-held" value="([^"]+)"', html)]


def _pictures(upload):
    with upload.file.open("rb") as file, Image.open(file) as photo:
        return photo.format, getattr(photo, "n_frames", 1)


@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "GIF", "AVIF"])
def test_an_animation_is_stored_whole_and_clean(client, url, active_member, fmt):
    client.force_login(active_member)

    response = _send(client, url, (f"wave.{fmt.lower()}", tagged_animation(fmt)))

    assert response.context["success"] is True
    upload = PhotoUpload.objects.get()
    assert (upload.title, _pictures(upload)) == ("wave", (fmt, 3))
    content = Path(upload.file.path).read_bytes()
    assert b"GPSLatitude" not in content and b"Tagged Camera" not in content
    assert upload.latitude is None
    with Image.open(io.BytesIO(upload.read_preview())) as preview:
        assert preview.size == (40, 20)


def test_the_place_of_an_avif_photo_is_kept_on_request(client, url, active_member):
    client.force_login(active_member)

    _send(client, url, ("lake.avif", tagged_photo("AVIF")), keep_position="on")

    upload = PhotoUpload.objects.get()
    assert (upload.latitude, upload.longitude) == PLACE
    assert b"GPSLatitude" not in Path(upload.file.path).read_bytes()


def test_the_form_offers_the_formats(client, url, active_member):
    client.force_login(active_member)

    html = client.get(url).content.decode()

    assert re.search(r'accept="[^"]*image/avif[^"]*image/gif', html)
    assert "held-photos" not in html


@pytest.fixture()
def question(client, url, active_member, small_limit):
    """The page after a photo, an animation and another photo."""
    client.force_login(active_member)
    return _send(
        client,
        url,
        ("lake.jpg", tagged_photo()),
        ("wave.webp", tagged_animation("WEBP")),
        ("hill.png", tagged_photo("PNG")),
        keep_position="on",
        title_prefix="",
    )


def _held_files():
    folder = Path(django_settings.PRIVATE_MEDIA_ROOT) / "held_photos"
    return list(folder.iterdir())


@pytest.mark.parametrize("choice", ["go", "stop"])
def test_the_photos_on_hold_are_deleted_after_the_answer(client, url, question, choice):
    assert len(_held_files()) == 3

    client.post(url, {"photos-held": _tokens(question), "photos-choice-1": choice})

    assert PhotoUpload.objects.exists()
    assert not _held_files()


def test_a_photo_that_was_refused_does_not_come_back(client, url, question):
    """Another field is wrong: the page asks again, without the refused photo."""
    answer = {"photos-held": _tokens(question), "photos-choice-1": "stop"}

    response = client.post(url, {**answer, "title_prefix": "x" * 200})

    assert not PhotoUpload.objects.exists()
    assert QUESTION not in response.content.decode()
    left = _tokens(response)
    assert len(left) == len(_held_files()) == 2
    client.post(url, {"photos-held": left})
    assert {upload.title for upload in PhotoUpload.objects.all()} == {"lake", "hill"}


def test_nothing_is_sent_before_the_answer(question):
    html = question.content.decode()

    assert not PhotoUpload.objects.exists()
    assert QUESTION in html and "wave.webp" in html
    assert html.count('type="radio"') == 2 and "2 other files are ready" in html
    assert len(_tokens(question)) == 3
    file_input = re.search(r'<input type="file"[^>]*>', html)[0]
    assert "required" not in file_input  # the browser would ask for the files again
    held = Path(django_settings.PRIVATE_MEDIA_ROOT) / "held_photos"
    for path in held.iterdir():
        content = path.read_bytes()
        assert b"GPSLatitude" not in content and b"Tagged Camera" not in content


def test_going_on_sends_all_the_photos(client, url, question):
    answer = {"photos-held": _tokens(question), "photos-choice-1": "go"}

    response = client.post(url, {**answer, "keep_position": "on"})

    assert response.context["success"] is True and not _tokens(response)
    uploads = {upload.title: upload for upload in PhotoUpload.objects.all()}
    assert set(uploads) == {"lake", "wave", "hill"}
    assert _pictures(uploads["wave"]) == ("WEBP", 1)
    for title in ("lake", "hill"):
        assert (uploads[title].latitude, uploads[title].longitude) == PLACE
    assert "wave" not in uploads["wave"].file.name


def test_stopping_leaves_out_one_photo_only(client, url, question):
    answer = {"photos-held": _tokens(question), "photos-choice-1": "stop"}

    response = client.post(url, answer)

    assert response.context["success"] is True
    uploads = PhotoUpload.objects.all()
    assert {upload.title for upload in uploads} == {"lake", "hill"}
    # The box is no longer ticked: the place goes away.
    assert {upload.latitude for upload in uploads} == {None}


def test_without_an_answer_the_question_comes_back(client, url, question):
    response = client.post(url, {"photos-held": _tokens(question)})

    assert QUESTION in response.content.decode()
    assert len(_tokens(response)) == 3
    assert not PhotoUpload.objects.exists()


def test_leaving_out_the_only_photo_sends_nothing(client, url, active_member, small_limit):
    client.force_login(active_member)
    response = _send(client, url, ("wave.gif", tagged_animation("GIF")))
    answer = {"photos-held": _tokens(response), "photos-choice-0": "stop"}

    response = client.post(url, answer)

    assert "You left out every photo" in response.content.decode()
    assert not PhotoUpload.objects.exists()


def test_a_changed_reference_sends_nothing(client, url, question):
    tokens = _tokens(question)

    response = client.post(url, {"photos-held": [tokens[0], "x" + tokens[2]]})

    assert "Choose it again" in response.content.decode()
    assert not PhotoUpload.objects.exists()


# ---------------------------------------------------------------------------
# The cover image of a contribution
# ---------------------------------------------------------------------------


@pytest.fixture()
def news_url():
    home = Page.objects.get(depth=2)
    home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    page = home.add_child(
        instance=ContributionsPage(title="Contributions", slug="contributions")
    )
    return page.url + page.reverse_subpage("submit_page_type", args=["news"])


NEWS = {"title": "Trip", "intro": "Short", "body": "Long"}


def test_a_cover_that_loses_something_asks_first(
    client, news_url, active_member, small_limit
):
    client.force_login(active_member)
    cover = SimpleUploadedFile("wave.avif", tagged_animation("AVIF"))

    response = client.post(news_url, {**NEWS, "cover_image": cover})

    assert QUESTION in response.content.decode()
    assert not NewsPage.objects.exists() and not PhotoUpload.objects.exists()

    (token,) = _tokens(response, "cover_image")
    answer = {"cover_image-held": token, "cover_image-choice-0": "go"}
    client.post(news_url, {**NEWS, **answer})

    upload = PhotoUpload.objects.get()
    assert upload.page.title == "Trip" and _pictures(upload) == ("AVIF", 1)
    assert "wave" not in upload.file.name
    assert not _held_files()


def test_the_page_can_be_sent_without_that_cover(
    client, news_url, active_member, small_limit
):
    client.force_login(active_member)
    cover = SimpleUploadedFile("wave.png", tagged_animation("PNG"))
    response = client.post(news_url, {**NEWS, "cover_image": cover})
    (token,) = _tokens(response, "cover_image")

    client.post(
        news_url, {**NEWS, "cover_image-held": token, "cover_image-choice-0": "stop"}
    )

    assert NewsPage.objects.get().title == "Trip"
    assert not PhotoUpload.objects.exists()
    assert not _held_files()


def test_an_animated_cover_is_kept_whole(client, news_url, active_member):
    client.force_login(active_member)
    cover = SimpleUploadedFile("wave.gif", tagged_animation("GIF"))

    client.post(news_url, {**NEWS, "cover_image": cover})

    assert _pictures(PhotoUpload.objects.get()) == ("GIF", 3)
