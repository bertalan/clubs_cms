"""clean_photo_uploads hides the photos that older versions made public."""

import io
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils import timezone
from wagtail.images import get_image_model
from wagtail.models import Collection, Page, ReferenceIndex

from apps.core.images import has_gps
from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    PhotoUploadFactory,
    tagged_photo,
)
from apps.website.models import NewsIndexPage, NewsPage, PartnerPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()


@pytest.fixture()
def clean(django_capture_on_commit_callbacks):
    def run(*args):
        out = io.StringIO()
        with django_capture_on_commit_callbacks(execute=True):
            call_command("clean_photo_uploads", *args, stdout=out)
        return out.getvalue()

    return run


def _older_upload(content=None, **kwargs):
    image = ImageFactory(file=ContentFile(content or tagged_photo(), "IMG_0001.jpg"))
    return PhotoUploadFactory(file=None, image=image, **kwargs)


def test_lists_and_changes_nothing_by_default(clean):
    pending = _older_upload()
    rejected = _older_upload(rejection_reason="Blurred")

    output = clean()

    assert f"Upload {pending.pk}" in output and f"Upload {rejected.pk}" in output
    assert "--apply" in output
    for upload in (pending, rejected):
        image = upload.image
        upload.refresh_from_db()
        assert upload.image == image and not upload.file
        assert Path(image.file.path).exists()


def test_pending_photo_moves_to_the_private_storage(clean):
    upload = _older_upload(title="Lake")
    public_paths = [
        Path(upload.image.file.path),
        Path(upload.image.get_rendition("fill-300x200").file.path),
    ]

    clean("--apply")

    upload.refresh_from_db()
    assert upload.is_pending and upload.image is None and upload.title == "Lake"
    with upload.file.open("rb") as photo:
        assert not has_gps(photo)
    assert not WagtailImage.objects.exists()
    assert not any(path.exists() for path in public_paths)


def test_rejected_photo_loses_the_image_and_keeps_the_record(clean):
    upload = _older_upload(rejection_reason="Blurred")
    public_path = Path(upload.image.file.path)

    clean("--apply")

    upload.refresh_from_db()
    assert upload.is_rejected and upload.image is None and not upload.file
    assert not public_path.exists()


@pytest.mark.parametrize("reason", ["", "Blurred"])
def test_image_used_by_a_page_is_kept_and_reported(clean, reason):
    upload = _older_upload(rejection_reason=reason)
    page = Page.objects.get(depth=2).add_child(
        instance=PartnerPage(title="Partner", slug="partner", logo=upload.image)
    )
    ReferenceIndex.create_or_update_for_object(page)

    output = clean("--apply")

    upload.refresh_from_db()
    assert upload.image and Path(upload.image.file.path).exists()
    assert "kept" in output and f"partnerpage {page.pk}" in output


def test_image_filed_in_an_album_is_kept_and_reported(clean):
    upload = _older_upload()
    root = Collection.get_first_root_node()
    album = root.add_child(instance=Collection(name="Rally"))
    upload.image.collection = album
    upload.image.save()

    output = clean("--apply")

    upload.refresh_from_db()
    assert upload.image
    assert f"collection {album.pk}" in output


@pytest.mark.parametrize("problem", ["not a photo", "missing"])
def test_unreadable_pending_photo_is_kept_and_reported(clean, problem):
    upload = _older_upload()
    path = Path(upload.image.file.path)
    if problem == "missing":
        path.unlink()
    else:
        path.write_bytes(b"not a photo")

    output = clean("--apply")

    upload.refresh_from_db()
    assert upload.image and not upload.file
    assert f"Upload {upload.pk}" in output and "cannot be read" in output


def test_approved_photos_are_only_counted(clean):
    tagged = _older_upload(is_approved=True)
    without_gps = PhotoUploadFactory(file=None, image=ImageFactory(), is_approved=True)
    content = Path(tagged.image.file.path).read_bytes()

    output = clean("--apply")

    assert "Approved photos with GPS data: 1" in output
    assert Path(tagged.image.file.path).read_bytes() == content
    assert PhotoUpload.objects.filter(
        pk__in=[tagged.pk, without_gps.pk], image__isnull=False
    ).count() == 2


# ---------------------------------------------------------------------------
# Cover images of contributions
# ---------------------------------------------------------------------------


def _older_draft(image=None, **kwargs):
    """A news article sent when the cover was public at once."""
    member = ClubUserFactory()
    image = image or ImageFactory(
        title="Trip",
        file=ContentFile(tagged_photo(), "IMG_0001.jpg"),
        uploaded_by_user=member,
    )
    home = Page.objects.get(depth=2)
    index = NewsIndexPage.objects.first() or home.add_child(
        instance=NewsIndexPage(title="News", slug="news")
    )
    page = NewsPage(title="Trip", slug=f"trip-{member.pk}", intro="Short", live=False)
    page.owner, page.cover_image = member, image
    for name, value in kwargs.items():
        setattr(page, name, value)
    index.add_child(instance=page)
    page.save_revision()
    ReferenceIndex.create_or_update_for_object(page)
    return page


def test_cover_of_a_waiting_contribution_becomes_private(clean):
    page = _older_draft()
    image = page.cover_image
    public_paths = [
        Path(image.file.path),
        Path(image.get_rendition("fill-300x200").file.path),
    ]

    assert f"Page {page.pk}" in clean()
    assert Path(image.file.path).exists() and not PhotoUpload.objects.exists()
    clean("--apply")

    page.refresh_from_db()
    upload = PhotoUpload.objects.get()
    assert page.cover_image is None and not WagtailImage.objects.exists()
    assert not any(path.exists() for path in public_paths)
    assert (upload.title, upload.uploaded_by) == ("Trip", page.owner)
    assert upload.page_id == page.pk and upload.is_pending
    with upload.file.open("rb") as photo:
        assert not has_gps(photo)

    # The draft still names the deleted image, and gets the cover back.
    page.get_latest_revision().publish()
    page.refresh_from_db()
    assert page.live and page.cover_image.title == "Trip"
    assert page.get_latest_revision_as_object().cover_image == page.cover_image


@pytest.mark.parametrize("case", ["published", "unpublished", "written by staff"])
def test_covers_that_nobody_has_to_approve_stay(clean, case):
    page = _older_draft(
        live=case == "published",
        first_published_at=None if case == "written by staff" else timezone.now(),
    )
    if case == "written by staff":
        page.save_revision(user=page.owner)

    assert "Nothing to clean" in clean("--apply")

    page.refresh_from_db()
    assert page.cover_image and Path(page.cover_image.file.path).exists()


def test_cover_used_elsewhere_is_kept_and_reported(clean):
    page = _older_draft()
    other = Page.objects.get(depth=2).add_child(
        instance=PartnerPage(title="Partner", slug="partner", logo=page.cover_image)
    )
    ReferenceIndex.create_or_update_for_object(other)

    output = clean("--apply")

    page.refresh_from_db()
    assert page.cover_image and not PhotoUpload.objects.exists()
    assert "kept" in output and f"partnerpage {other.pk}" in output


def test_a_second_run_finds_nothing(clean):
    _older_upload()
    _older_draft()
    clean("--apply")

    assert "Nothing to clean" in clean("--apply")
