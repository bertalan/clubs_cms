"""The cover image of a contribution stays private until its page is published."""

from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone
from wagtail.images import get_image_model
from wagtail.models import GroupPagePermission, Page

from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    PhotoUploadFactory,
)
from apps.website.models import GalleryPage, NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def gallery(home):
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def draft(home, active_member):
    """A news article as the contributions form leaves it."""
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    page = index.add_child(
        instance=NewsPage(
            title="Trip",
            slug="trip",
            intro="Short",
            owner=active_member,
            live=False,
            has_unpublished_changes=True,
        )
    )
    page.save_revision()
    return page


@pytest.fixture()
def cover(draft, active_member):
    return PhotoUploadFactory(title="Trip", uploaded_by=active_member, page=draft)


@pytest.fixture()
def editor(home):
    """Edits and publishes pages in the Wagtail admin, without ``is_staff``."""
    group = Group.objects.create(name="Web editors")
    group.permissions.add(Permission.objects.get(codename="access_admin"))
    for codename in ("change_page", "publish_page"):
        GroupPagePermission.objects.create(
            group=group,
            page=home,
            permission=Permission.objects.get(codename=codename),
        )
    user = ClubUserFactory()
    user.groups.add(group)
    return user


@pytest.fixture()
def on_commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _admin_preview(upload):
    return reverse("photo_upload_preview", args=[upload.pk])


# ---------------------------------------------------------------------------
# Approval: the page is published
# ---------------------------------------------------------------------------


def test_publishing_the_page_approves_the_cover(draft, cover, on_commit):
    private_path = Path(cover.file.path)

    with on_commit():
        draft.get_latest_revision().publish()

    draft.refresh_from_db()
    cover.refresh_from_db()
    assert draft.cover_image and draft.cover_image == cover.image
    assert draft.cover_image.title == "Trip"
    assert draft.cover_image.uploaded_by_user == cover.uploaded_by
    assert cover.is_approved and not cover.file and not private_path.exists()


def test_the_cover_survives_the_next_edits(draft, cover):
    newer = draft.get_latest_revision_as_object()
    newer.title = "Trip, second part"
    newer.save_revision()

    draft.revisions.order_by("pk").first().publish()

    draft.refresh_from_db()
    image = draft.cover_image
    assert image
    draft.get_latest_revision().publish()
    draft.refresh_from_db()
    assert (draft.title, draft.cover_image) == ("Trip, second part", image)


def test_a_scheduled_page_keeps_the_cover_private_until_the_date(draft, cover):
    draft.go_live_at = timezone.now() + timedelta(days=1)
    draft.save_revision().publish()

    cover.refresh_from_db()
    assert cover.is_pending and cover.file
    assert not WagtailImage.objects.exists()


def test_another_cover_chosen_by_the_staff_wins(draft, cover, on_commit):
    private_path = Path(cover.file.path)
    draft.cover_image = chosen = ImageFactory()

    with on_commit():
        draft.save_revision().publish()

    draft.refresh_from_db()
    cover.refresh_from_db()
    assert draft.cover_image == chosen
    assert cover.is_rejected and not private_path.exists()
    assert WagtailImage.objects.count() == 1


def test_publishing_in_the_admin_records_who_approved(client, draft, cover, editor):
    client.force_login(editor)
    url = reverse("wagtailadmin_pages:edit", args=[draft.pk])
    page = client.get(url)
    assert _admin_preview(cover) in page.content.decode()

    response = client.post(
        url,
        {
            "title": "Trip",
            "slug": "trip",
            "intro": "Short",
            "display_date": "2026-12-29",
            "body-count": "0",
            "action-publish": "1",
        },
    )

    assert response.status_code == 302, response.context["form"].errors
    draft.refresh_from_db()
    cover.refresh_from_db()
    assert draft.live and draft.cover_image == cover.image
    assert cover.approved_by == editor
    assert _admin_preview(cover) not in client.get(url).content.decode()


def test_a_missing_cover_file_does_not_block_the_page(client, draft, cover, editor):
    Path(cover.file.path).unlink()
    client.force_login(editor)

    response = client.post(
        reverse("wagtailadmin_pages:edit", args=[draft.pk]),
        {
            "title": "Trip",
            "slug": "trip",
            "intro": "Short",
            "display_date": "2026-12-29",
            "body-count": "0",
            "action-publish": "1",
        },
        follow=True,
    )

    draft.refresh_from_db()
    cover.refresh_from_db()
    assert draft.live and draft.cover_image is None
    assert cover.is_pending and not WagtailImage.objects.exists()
    texts = [str(message) for message in response.context["messages"]]
    assert any("cover image" in text for text in texts)


# ---------------------------------------------------------------------------
# Refusal: from the photo queue, or together with the page
# ---------------------------------------------------------------------------


def test_the_queue_can_refuse_a_cover_but_not_approve_it(
    client, gallery, draft, cover, staff_user, on_commit
):
    private_path = Path(cover.file.path)
    client.force_login(staff_user)

    def url(name, **kwargs):
        return gallery.url + gallery.reverse_subpage(name, kwargs=kwargs)

    html = client.get(url("moderation_queue")).content.decode()
    assert url("reject_photo", pk=cover.pk) in html
    assert url("approve_photo", pk=cover.pk) not in html
    assert reverse("wagtailadmin_pages:edit", args=[draft.pk]) in html
    assert client.post(url("approve_photo", pk=cover.pk)).status_code == 404

    with on_commit():
        client.post(url("reject_photo", pk=cover.pk), {"reason": "Blurred"})
    draft.get_latest_revision().publish()

    draft.refresh_from_db()
    cover.refresh_from_db()
    assert draft.live and draft.cover_image is None
    assert cover.rejection_reason == "Blurred" and not private_path.exists()


def test_deleting_the_draft_deletes_the_cover(draft, cover, on_commit):
    private_path = Path(cover.file.path)

    with on_commit():
        draft.delete()

    assert not type(cover).objects.exists() and not private_path.exists()


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("viewer", ["author", "staff", "editor"])
def test_preview_for_the_author_and_the_moderators(
    client, gallery, cover, staff_user, editor, viewer
):
    user = {"author": cover.uploaded_by, "staff": staff_user, "editor": editor}[viewer]
    client.force_login(user)
    route = gallery.reverse_subpage("photo_preview", kwargs={"pk": cover.pk})

    response = client.get(gallery.url + route)

    assert response.status_code == 200
    assert response["Content-Type"] == "image/webp"
    assert response["Cache-Control"] == "private, no-store"


def test_preview_in_the_admin_does_not_need_a_gallery(client, cover, editor):
    client.force_login(editor)

    assert client.get(_admin_preview(cover)).status_code == 200


def test_an_editor_does_not_see_other_photos(client, editor):
    client.force_login(editor)

    # Django first redirects an unknown address to the one with the language.
    response = client.get(_admin_preview(PhotoUploadFactory()), follow=True)

    assert response.status_code == 404


@pytest.mark.parametrize("viewer", ["anonymous", "another member"])
def test_preview_is_404_for_others(client, gallery, cover, viewer):
    if viewer == "another member":
        client.force_login(ClubUserFactory())
    route = gallery.reverse_subpage("photo_preview", kwargs={"pk": cover.pk})

    assert client.get(gallery.url + route).status_code == 404
