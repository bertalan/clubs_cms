"""clean_photo_uploads hides the photos that older versions made public."""

import io
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core import mail
from django.core.files.base import ContentFile
from django.core.mail import EmailMultiAlternatives
from django.core.management import CommandError, call_command
from django.utils import timezone, translation
from django.utils.formats import date_format
from wagtail.images import get_image_model
from wagtail.models import Collection, Locale, Page, ReferenceIndex

from apps.core.images import has_gps
from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    PhotoUploadFactory,
    tagged_photo,
)
from apps.notifications.models import NotificationQueue
from apps.website.management.commands import clean_photo_uploads
from apps.website.models import GalleryPage, NewsIndexPage, NewsPage, PartnerPage
from apps.website.models.uploads import PhotoUpload
from apps.website.services_photos import delete_expired_positions

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()
LATITUDE, LONGITUDE = Decimal("45.5"), Decimal("9.25")  # of tagged_photo()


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


# ---------------------------------------------------------------------------
# The position in the file of a photo
# ---------------------------------------------------------------------------


def _position(upload):
    upload.refresh_from_db()
    return upload.latitude, upload.longitude, upload.position_confirm_by


def _in_90_days():
    return timezone.localdate() + timedelta(days=90)


def test_position_of_a_published_photo_waits_for_its_author(clean):
    upload = _older_upload(is_approved=True)
    image = upload.image
    public_paths = [
        Path(image.file.path),
        Path(image.get_rendition("fill-300x200").file.path),
    ]
    plain = PhotoUploadFactory(file=None, image=ImageFactory(), is_approved=True)
    plain_file = plain.image.file.name

    output = clean("--apply")

    assert _position(upload) == (LATITUDE, LONGITUDE, _in_90_days())
    assert upload.is_approved and upload.image == image
    assert not any(path.exists() for path in public_paths)
    with upload.image.file.open("rb") as photo:
        assert not has_gps(photo)
    assert _position(plain) == (None, None, None)
    assert plain.image.file.name == plain_file
    assert "Published photos with a position in the file: 1" in output


def test_dry_run_counts_positions_without_printing_them(clean, gallery):
    upload = _older_upload(is_approved=True)
    content = Path(upload.image.file.path).read_bytes()

    output = clean()

    assert f"Upload {upload.pk}" in output
    assert "Published photos with a position in the file: 1" in output
    assert "Authors to ask: 1" in output
    assert "45" not in output.replace(f"image {upload.image_id}", "")
    assert _position(upload) == (None, None, None)
    assert Path(upload.image.file.path).read_bytes() == content
    assert not NotificationQueue.objects.exists() and not mail.outbox


def test_a_second_run_keeps_deadlines_and_deletions(clean):
    waiting, deleted = (_older_upload(is_approved=True) for _ in range(2))
    clean("--apply")
    soon = timezone.localdate() + timedelta(days=3)
    PhotoUpload.objects.filter(pk=waiting.pk).update(position_confirm_by=soon)
    deleted.refresh_from_db()
    deleted.discard_position()
    deleted.save()

    clean("--apply")

    assert _position(waiting) == (LATITUDE, LONGITUDE, soon)
    assert _position(deleted) == (None, None, None)


@pytest.mark.parametrize("stop_in", ["clean_public_image", "PhotoUpload.save"])
def test_no_position_is_lost_if_the_run_stops(clean, monkeypatch, stop_in):
    done, stopped = (_older_upload(is_approved=True) for _ in range(2))
    owner = (
        PhotoUpload if stop_in == "PhotoUpload.save" else clean_photo_uploads
    )
    name = stop_in.rpartition(".")[2]
    original, calls = getattr(owner, name), []

    def stop_at_the_second(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(owner, name, stop_at_the_second)
        with pytest.raises(KeyboardInterrupt):
            clean("--apply")

    assert _position(done) == (LATITUDE, LONGITUDE, _in_90_days())
    assert _position(stopped) == (None, None, None)
    with stopped.image.file.open("rb") as photo:
        assert has_gps(photo)

    clean("--apply")
    assert _position(stopped) == (LATITUDE, LONGITUDE, _in_90_days())
    with stopped.image.file.open("rb") as photo:
        assert not has_gps(photo)


def test_impossible_position_is_only_removed_from_the_file(clean, monkeypatch):
    upload = _older_upload(is_approved=True)
    monkeypatch.setattr("apps.website.models.uploads.read_position", lambda photo: None)

    clean("--apply")

    assert _position(upload) == (None, None, None)
    with upload.image.file.open("rb") as photo:
        assert not has_gps(photo)
    assert not NotificationQueue.objects.exists()


def test_published_photo_that_cannot_be_cleaned_is_reported(clean, settings):
    settings.PHOTO_MAX_PIXELS = 1
    upload = _older_upload(is_approved=True)
    missing = PhotoUploadFactory(file=None, image=ImageFactory(), is_approved=True)
    Path(missing.image.file.path).unlink()

    output = clean("--apply")

    assert _position(upload) == (None, None, None)
    assert Path(upload.image.file.path).exists()
    assert f"Upload {upload.pk}" in output and "kept" in output
    assert "Published photos that cannot be read: 1" in output


def test_position_of_a_waiting_photo_is_kept_for_its_author_too(clean):
    upload = _older_upload()

    clean("--apply")

    assert _position(upload) == (LATITUDE, LONGITUDE, _in_90_days())
    assert upload.is_pending and upload.file


def _staff_image(content=None, name="IMG_0001.jpg", **kwargs):
    return ImageFactory(file=ContentFile(content or tagged_photo(), name), **kwargs)


def _file_of(image):
    image.refresh_from_db()
    return image.file.path


def test_dry_run_only_lists_the_images_of_the_staff(clean):
    image = _staff_image(title="Mario Rossi")
    before = Path(image.file.path).read_bytes()

    output = clean()

    (line,) = [text for text in output.splitlines() if text.startswith("Image ")]
    assert line == f"Image {image.pk}: position in the public file, clean the file"
    assert "Other public images with a position in the file: 1" in output
    assert "Nothing was changed. Run with --apply to do it." in output
    assert not [text for text in ("Mario Rossi", "45.5", "9.25") if text in output]
    assert Path(image.file.path).read_bytes() == before


def test_image_of_the_staff_is_cleaned_and_nobody_is_asked(clean):
    image = _staff_image(uploaded_by_user=ClubUserFactory(is_staff=True))
    old, untouched = Path(image.file.path), ImageFactory()
    rendition = Path(image.get_rendition("max-10x10").file.path)

    output = clean("--apply")

    assert "Other public images with a position in the file: 1" in output
    assert "Authors to ask: 0" in output
    image.refresh_from_db()
    with image.file.open("rb") as photo:
        assert not has_gps(photo)
    assert not old.exists() and not rendition.exists()
    assert (image.width, image.height) == (20, 40)
    assert Path(untouched.file.path).exists()
    assert not PhotoUpload.objects.exists() and not mail.outbox
    assert not NotificationQueue.objects.exists()

    assert "Nothing to clean" in clean("--apply")


def test_photo_of_a_deleted_member_is_cleaned(clean):
    upload = _older_upload(is_approved=True)
    image = upload.image
    upload.uploaded_by.delete()  # and the record with it, not the public image

    clean("--apply")

    image.refresh_from_db()
    with image.file.open("rb") as photo:
        assert not has_gps(photo)


def test_image_of_the_staff_that_cannot_be_cleaned_is_reported(clean, settings):
    image = _staff_image()
    other = _staff_image(tagged_photo("PNG"), "small.png")
    settings.PHOTO_MAX_PIXELS = 1000  # 800 pixels are too many for a PNG only

    for output in (clean(), clean("--apply")):
        assert f"Image {image.pk}: position in the public file, clean the file" in output
        assert (
            f"Image {other.pk}: position in the public file, cannot be cleaned, "
            "replace it by hand"
        ) in output
    assert not has_gps(io.BytesIO(Path(_file_of(image)).read_bytes()))
    assert has_gps(io.BytesIO(Path(_file_of(other)).read_bytes()))


# ---------------------------------------------------------------------------
# The notice to the authors
# ---------------------------------------------------------------------------


@pytest.fixture
def gallery():
    """The page with "My uploads", where the authors answer."""
    return Page.objects.get(depth=2).add_child(
        instance=GalleryPage(title="Gallery", slug="gallery")
    )


@pytest.mark.parametrize("is_draft", [False, True])
def test_without_a_gallery_online_nobody_is_asked(clean, request, is_draft):
    """A notice without a link would ask a question that has no place for the answer."""
    if is_draft:
        request.getfixturevalue("gallery").unpublish()
    upload = _older_upload(is_approved=True)

    for output in (clean(), clean("--apply"), clean("--apply")):
        assert "Authors to ask: 0" in output
        assert "no gallery page online" in output

    assert not mail.outbox
    assert not NotificationQueue.objects.exists()
    # The place is out of the public file, and only the author could see it.
    assert not has_gps(io.BytesIO(Path(_file_of(upload.image)).read_bytes()))
    assert _position(upload) == (LATITUDE, LONGITUDE, _in_90_days())
    assert not upload.position_for(ClubUserFactory(is_staff=True, is_superuser=True))


def test_a_place_that_nobody_was_asked_about_is_deleted_too(clean):
    upload = _older_upload(is_approved=True)
    clean("--apply")
    PhotoUpload.objects.update(position_confirm_by=timezone.localdate() - timedelta(days=1))

    delete_expired_positions()

    assert _position(upload) == (None, None, None)
    assert "Nothing to clean." in clean()


def test_the_authors_are_asked_when_the_gallery_is_there(clean, request):
    upload = _older_upload(is_approved=True)
    clean("--apply")
    request.getfixturevalue("gallery")

    output = clean("--apply")

    assert "Authors to ask: 1" in output and "1 sent" in output
    (message,) = mail.outbox
    assert message.to == [upload.uploaded_by.email]
    assert "/gallery/my-uploads/" in message.alternatives[0].content


def test_each_author_gets_one_notice(clean, gallery):
    author, other = ClubUserFactory(), ClubUserFactory(email_notifications=False)
    for user in (author, author, other):
        _older_upload(is_approved=True, uploaded_by=user)

    assert "Authors to ask: 2" in clean("--apply")
    assert "Authors to ask: 0" in clean("--apply")

    (message,) = mail.outbox
    assert message.to == [author.email]
    assert "/gallery/my-uploads/" in str(message.alternatives[0])
    text = f"{message.subject} {message.body} {message.alternatives[0]}"
    assert "45.5" not in text and "9.25" not in text
    notices = NotificationQueue.objects.filter(notification_type="photo_position")
    assert set(notices.values_list("recipient", "channel", "status")) == {
        (author.pk, "email", "sent"),
        (author.pk, "in_app", "sent"),
        (other.pk, "in_app", "sent"),
    }


def test_the_notice_has_the_language_of_the_member_emails(clean, settings):
    settings.MEMBER_EMAIL_LANGUAGE = "it"
    gallery = Page.objects.get(depth=2).add_child(
        instance=GalleryPage(title="Gallery", slug="gallery")
    )
    italian, _ = Locale.objects.get_or_create(language_code="it")
    gallery.copy_for_translation(italian, copy_parents=True, alias=True)
    _older_upload(is_approved=True)  # its author never chose a language

    clean("--apply")

    with translation.override("it"):
        deadline = date_format(_in_90_days())
    with translation.override("en"):
        assert deadline != date_format(_in_90_days())
    (message,) = mail.outbox
    assert deadline in message.body
    assert '<html lang="it">' in message.alternatives[0].content
    in_app = NotificationQueue.objects.get(channel="in_app")
    assert deadline in in_app.body
    assert "/it/" in in_app.url and in_app.url.endswith("/my-uploads/")


def _email_fails(author, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("the mail server is down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", refuse)


def _five_emails_today(author, monkeypatch):
    for _ in range(5):
        NotificationQueue.objects.create(
            recipient=author, channel="email", status="sent", sent_at=timezone.now()
        )


def _no_address(author, monkeypatch):
    type(author).objects.filter(pk=author.pk).update(email="")


@pytest.mark.parametrize(
    "problem, result",
    [(_email_fails, "failed"), (_five_emails_today, "skipped"), (_no_address, "skipped")],
)
def test_an_author_without_the_email_is_asked_again(clean, gallery, monkeypatch, problem, result):
    author, told = ClubUserFactory(), ClubUserFactory()
    _older_upload(is_approved=True, uploaded_by=told)
    clean("--apply")
    _older_upload(is_approved=True, uploaded_by=author)
    address = author.email

    with monkeypatch.context() as patch:
        problem(author, patch)
        output = clean("--apply")
    assert f"1 {result}" in output and "0 sent" in output
    assert len(mail.outbox) == 1
    assert "Authors to ask: 1" in clean()

    type(author).objects.filter(pk=author.pk).update(email=address)
    NotificationQueue.objects.exclude(notification_type="photo_position").delete()
    assert "1 sent, 0 failed, 0 skipped" in clean("--apply")
    assert "Authors to ask: 0" in clean("--apply")

    assert [message.to for message in mail.outbox] == [[told.email], [address]]
    # The site shows the notice once.
    assert author.notifications.filter(channel="in_app").count() == 1


def test_an_email_that_still_waits_is_not_written_twice(clean):
    upload = _older_upload(is_approved=True)
    NotificationQueue.objects.create(
        notification_type="photo_position",
        recipient=upload.uploaded_by,
        channel="email",
        status="pending",
    )

    assert "Authors to ask: 0" in clean("--apply")
    assert not mail.outbox


def test_a_run_stopped_during_an_email_asks_that_author_again(clean, gallery, monkeypatch):
    upload = _older_upload(is_approved=True)

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(EmailMultiAlternatives, "send", stop)
        with pytest.raises(KeyboardInterrupt):
            clean("--apply")

    clean("--apply")
    (message,) = mail.outbox
    assert message.to == [upload.uploaded_by.email]


def test_an_author_who_turned_emails_off_is_told_on_the_site(clean, gallery):
    author = ClubUserFactory(email_notifications=False)
    _older_upload(is_approved=True, uploaded_by=author)

    assert "told only on the site: 1" in clean("--apply")
    assert "Authors to ask: 0" in clean("--apply")

    # With the emails on again there is one to send, and no second notice.
    author.email_notifications = True
    author.save()
    assert "1 sent" in clean("--apply")
    assert len(mail.outbox) == 1
    assert author.notifications.filter(channel="in_app").count() == 1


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


def test_position_of_a_waiting_cover_is_kept_for_its_author_too(clean, gallery):
    page = _older_draft()

    assert "Authors to ask: 1" in clean()
    clean("--apply")

    upload = page.cover_upload
    assert _position(upload) == (LATITUDE, LONGITUDE, _in_90_days())
    assert upload.is_pending


@pytest.mark.parametrize("live", [True, False], ids=["published", "unpublished"])
def test_cover_of_a_published_contribution_loses_its_position(clean, gallery, live):
    page = _older_draft(live=live, first_published_at=timezone.now())
    image = page.cover_image
    public_paths = [
        Path(image.file.path),
        Path(image.get_rendition("fill-300x200").file.path),
    ]
    content = public_paths[0].read_bytes()

    output = clean()
    assert f"Page {page.pk}, image {image.pk}" in output
    assert "Published photos with a position in the file: 1" in output
    assert "Authors to ask: 1" in output
    assert "45.5" not in output and "9.25" not in output
    assert public_paths[0].read_bytes() == content
    assert not PhotoUpload.objects.exists() and not mail.outbox

    clean("--apply")

    page.refresh_from_db()
    assert page.cover_image == image and page.live == live
    assert not any(path.exists() for path in public_paths)
    with page.cover_image.file.open("rb") as photo:
        assert not has_gps(photo)
    upload = PhotoUpload.objects.get()
    assert (upload.page_id, upload.image, upload.uploaded_by) == (
        page.pk,
        image,
        page.owner,
    )
    assert upload.is_approved
    assert _position(upload) == (LATITUDE, LONGITUDE, _in_90_days())
    (message,) = mail.outbox
    assert message.to == [page.owner.email]

    assert "Nothing to clean" in clean("--apply")


def test_published_cover_shared_by_two_pages_is_cleaned_once(clean):
    page = _older_draft(live=True, first_published_at=timezone.now())
    _older_draft(
        page.cover_image,
        live=True,
        first_published_at=timezone.now(),
        owner=page.owner,
    )

    for output in (clean(), clean("--apply")):
        assert "Published photos with a position in the file: 1" in output
        assert "Other public images with a position in the file: 0" in output
    assert PhotoUpload.objects.count() == 1


def test_published_cover_without_a_position_is_not_touched(clean):
    image = ImageFactory()
    page = _older_draft(image, live=True, first_published_at=timezone.now())
    image.uploaded_by_user = page.owner
    image.save()

    assert "Nothing to clean" in clean("--apply")

    image.refresh_from_db()
    assert Path(image.file.path).exists() and not PhotoUpload.objects.exists()


@pytest.mark.parametrize("live", [True, False], ids=["published", "draft"])
def test_cover_chosen_by_the_staff_is_cleaned_and_not_asked_about(clean, live):
    page = _older_draft(
        live=live, first_published_at=timezone.now() if live else None
    )
    page.save_revision(user=page.owner)

    output = clean("--apply")

    assert "Authors to ask: 0" in output
    assert "Other public images with a position in the file: 1" in output
    page.refresh_from_db()
    with page.cover_image.file.open("rb") as photo:
        assert not has_gps(photo)
    assert not PhotoUpload.objects.exists()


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


def test_cover_shared_by_two_drafts_is_kept_and_reported(clean):
    page = _older_draft()
    italian, _ = Locale.objects.get_or_create(language_code="it")
    translated = page.copy_for_translation(italian, copy_parents=True)
    # Nobody ran rebuild_references_index: the index does not know the pages.
    ReferenceIndex.objects.all().delete()

    output = clean("--apply")

    for draft, other in ((page, translated), (translated, page)):
        draft.refresh_from_db()
        assert draft.cover_image and Path(draft.cover_image.file.path).exists()
        line = f"Page {draft.pk}, image {draft.cover_image_id}: kept, used by"
        assert f"{line} newspage {other.pk}\n" in output
    assert not PhotoUpload.objects.exists()


def test_a_second_run_finds_nothing(clean):
    _older_upload()
    _older_draft()
    clean("--apply")

    assert "Nothing to clean" in clean("--apply")


@pytest.mark.parametrize("owner", [0, 1000], ids=["root", "service-user"])
def test_root_never_writes_in_the_folder_of_another_user(
    clean, settings, tmp_path, monkeypatch, owner
):
    upload = _older_upload()
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    settings.PRIVATE_MEDIA_ROOT.mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    try:
        os.chown(settings.PRIVATE_MEDIA_ROOT, owner, -1)
    except PermissionError:
        pytest.skip("only root can give a folder to another user")

    assert f"Upload {upload.pk}" in clean()  # the list writes nothing
    if owner == 0:  # in Docker the application is root too
        clean("--apply")
    else:
        with pytest.raises(CommandError, match="its owner"):
            clean("--apply")

    upload.refresh_from_db()
    assert bool(upload.file) == (owner == 0)
