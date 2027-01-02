"""The way to the upload of photos, and the reason for who cannot send them."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Collection, GroupCollectionPermission, Page

from apps.core.models import ContributionsPage
from apps.factories import ClubUserFactory, PhotoUploadFactory, ProductFactory
from apps.website.models import GalleryPage, MembershipPlansPage

pytestmark = pytest.mark.django_db

RULE = "Only members with an active membership can send photos."
NOT_INCLUDED = "Your membership does not include gallery upload privileges."
PLANS = "View Membership Plans"
PANEL = "Add photos in the admin"


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def gallery(home):
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def hub(home, gallery):
    return home.add_child(instance=ContributionsPage(title="Contributions", slug="hub"))


@pytest.fixture()
def plans(home):
    return home.add_child(instance=MembershipPlansPage(title="Join", slug="plans"))


@pytest.fixture()
def outsider():
    return ClubUserFactory(membership_expiry=timezone.localdate() - timedelta(days=1))


@pytest.fixture()
def member_without_uploads():
    member = ClubUserFactory(membership_expiry=timezone.localdate() + timedelta(days=9))
    member.products.add(ProductFactory(grants_upload=False))
    return member


def main(client, page, path="", status=200):
    response = client.get(page.url + path)
    assert response.status_code == status
    return BeautifulSoup(response.content, "html.parser").main


def leads_to(part, address):
    return bool(part.select(f'a[href="{address}"]'))


def test_a_member_finds_the_way_in_the_gallery_and_near_the_contributions(
    client, gallery, hub, active_member
):
    client.force_login(active_member)

    for page in (gallery, hub):
        part = main(client, page)
        assert leads_to(part, gallery.url + "upload/")
        assert leads_to(part, gallery.url + "my-uploads/")
        assert not part.select(".refusal")
    assert main(client, gallery, "upload/").select("form")


def test_the_own_photos_have_one_button_to_send_more(client, gallery, active_member):
    client.force_login(active_member)

    for name in ("Upload your first photo", "Upload More Photos"):
        part = main(client, gallery, "my-uploads/")
        [button] = part.select(f'a[href="{gallery.url}upload/"]')
        assert button.get_text(strip=True) == name
        assert "btn--primary" in button["class"]
        PhotoUploadFactory(uploaded_by=active_member)


def test_the_own_photos_are_the_second_level_of_the_page(client, gallery, active_member):
    client.force_login(active_member)
    PhotoUploadFactory(uploaded_by=active_member)

    headings = main(client, gallery, "my-uploads/").select("h1, h2, h3, h4")

    assert [heading.name for heading in headings] == ["h1", "h2"]


def test_who_cannot_send_photos_reads_why_in_the_gallery(
    client, gallery, hub, plans, outsider
):
    client.force_login(outsider)
    part = main(client, gallery)
    reason = part.select_one(".refusal p").get_text(strip=True)

    assert reason.startswith(f"{RULE} Your membership expired on ")
    assert leads_to(part, plans.url)
    assert leads_to(part, gallery.url + "my-uploads/"), "the photos sent before"
    for page, path in ((gallery, ""), (gallery, "my-uploads/"), (hub, "")):
        assert not leads_to(main(client, page, path), gallery.url + "upload/")
    assert reason in main(client, gallery, "my-uploads/").get_text()
    assert reason in main(client, gallery, "upload/", 403).get_text()


def test_the_contributions_page_says_the_reason_once(client, hub, gallery, outsider):
    """The one about the contributions. The own photos are still there."""
    client.force_login(outsider)

    part = main(client, hub)

    assert len(part.select(".refusal")) == 1
    assert RULE not in part.get_text()
    assert leads_to(part, gallery.url + "my-uploads/")


def test_a_membership_without_photos_leads_to_the_plans(
    client, gallery, hub, plans, member_without_uploads
):
    client.force_login(member_without_uploads)

    for page, path, status in (
        (gallery, "", 200),
        (gallery, "my-uploads/", 200),
        (hub, "", 200),
        (gallery, "upload/", 403),
    ):
        part = main(client, page, path, status)
        assert NOT_INCLUDED in part.get_text()
        links = {a.get_text(strip=True): a["href"] for a in part.select(".ways-out a")}
        assert links[PLANS] == plans.url
        assert not leads_to(part, gallery.url + "upload/")
    assert leads_to(main(client, hub), hub.url + "submit/"), "only the photos are closed"


def test_a_visitor_reads_who_sends_the_photos(client, gallery, hub):
    part = main(client, gallery)

    assert part.select_one(".refusal p").get_text(strip=True) == (
        f"{RULE} If you are a member, log in."
    )
    assert leads_to(part, f"{reverse('account_login')}?next={gallery.url}")
    assert not leads_to(part, gallery.url + "my-uploads/")
    assert not main(client, hub).select(".send-photos")


def test_an_open_album_has_no_reason(client, gallery, outsider):
    """The box is for the page of the gallery, not for each album."""
    gallery.root_collection = Collection.get_first_root_node().add_child(name="Albums")
    gallery.save()
    album = gallery.root_collection.add_child(name="Rally")
    for user in (None, outsider):
        if user:
            client.force_login(user)
        assert main(client, gallery).select(".refusal")
        assert not main(client, gallery, f"?album={album.pk}").select(".refusal")


def test_who_adds_photos_in_the_admin_has_a_link(client, gallery):
    boss = ClubUserFactory(membership_expiry=None, is_staff=True, is_superuser=True)
    editor = ClubUserFactory(membership_expiry=None)
    editor.user_permissions.add(Permission.objects.get(codename="access_admin"))
    group = Group.objects.create(name=f"Photographers {editor.pk}")
    GroupCollectionPermission.objects.create(
        group=group,
        collection=Collection.get_first_root_node(),
        permission=Permission.objects.get(codename="add_image"),
    )
    editor.groups.add(group)
    for user in (boss, editor):
        client.force_login(user)
        for path, status in (("", 200), ("upload/", 403)):
            part = main(client, gallery, path, status)
            [link] = [a for a in part.select(".ways-out a") if a.get_text(strip=True) == PANEL]
            assert client.get(link["href"]).status_code == 200

    client.force_login(ClubUserFactory(membership_expiry=None, is_staff=True))
    assert PANEL not in main(client, gallery).get_text()


def test_without_a_gallery_the_contributions_say_nothing_of_photos(
    client, home, active_member
):
    hub = home.add_child(instance=ContributionsPage(title="Contributions", slug="hub"))
    client.force_login(active_member)

    assert not main(client, hub).select(".send-photos")
