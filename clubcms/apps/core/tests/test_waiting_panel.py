"""The home page of the admin says what waits for an answer, to those who can give it."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone
from wagtail.models import GroupPagePermission, Locale, Page

from apps.core.models import ContributionPage, ContributionsPage
from apps.core.views_contributions import waiting_contributions
from apps.factories import ClubUserFactory, PhotoUploadFactory, ProductFactory
from apps.members.models import MembershipRequest
from apps.website.models import EventDetailPage, EventsPage, GalleryPage, NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def news(home):
    return home.add_child(instance=NewsIndexPage(title="News", slug="news"))


@pytest.fixture()
def gallery(home):
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def person():
    """A function that makes someone who can enter the admin, with some permissions."""

    def make(*codenames, publishes=None, is_staff=False):
        user = ClubUserFactory(is_staff=is_staff)
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        if publishes:
            group = Group.objects.create(name=f"Editors {user.pk}")
            for codename in ("change_page", "publish_page"):
                GroupPagePermission.objects.create(
                    group=group,
                    page=publishes,
                    permission=Permission.objects.get(codename=codename),
                )
            user.groups.add(group)
        return user

    return make


def panel(client, user):
    """The sentences of the panel, each with the address of its link."""
    client.force_login(user)
    page = client.get(reverse("wagtailadmin_home"))
    assert page.status_code == 200
    found = {}
    for line in BeautifulSoup(page.content, "html.parser").select(".help-info p"):
        if line.a:
            address = line.a.extract()["href"]
            found[" ".join(line.get_text().split())] = address
    return found


def draft(section, owner, model=NewsPage, **fields):
    page = section.add_child(
        instance=model(title="A ride", owner=owner, live=False, **fields)
    )
    page.save_revision()
    return page


def ask(product=None, **fields):
    return MembershipRequest.objects.create(
        user=ClubUserFactory(), product=product or ProductFactory(), **fields
    )


def test_who_can_decide_sees_what_waits(client, home, news, gallery):
    PhotoUploadFactory.create_batch(2)
    ask()
    draft(news, ClubUserFactory())
    boss = ClubUserFactory(is_staff=True, is_superuser=True)

    found = panel(client, boss)

    assert found == {
        "2 photos wait for your decision.": gallery.url + "moderation/",
        "1 membership request waits for your decision.": reverse("membership_requests:index")
        + "?status=pending",
        "1 contribution of the members waits for your decision.": reverse(
            "waiting_contributions"
        ),
    }
    for address in found.values():
        answer = client.get(address)
        assert answer.status_code == 200, address


def test_nothing_waits_and_nothing_is_said(client, news, gallery):
    PhotoUploadFactory(is_approved=True)
    PhotoUploadFactory(rejection_reason="Too dark")
    ask(status="approved")
    ask(status="rejected")

    assert panel(client, ClubUserFactory(is_staff=True, is_superuser=True)) == {}


def test_each_line_is_for_who_can_decide(client, home, news, gallery, person):
    PhotoUploadFactory()
    ask()
    draft(news, ClubUserFactory())

    def words(user):
        return [line.split(" ", 1)[1].split(" wait")[0] for line in panel(client, user)]

    assert words(person()) == []
    assert words(person("view_membershiprequest")) == []
    assert words(person("change_membershiprequest")) == ["membership request"]
    assert words(person(is_staff=True)) == ["photo"]
    assert words(person(publishes=news)) == ["contribution of the members"]
    assert words(person(publishes=gallery)) == [], "another part of the site"


def test_the_photos_need_a_gallery(client, person):
    PhotoUploadFactory()

    assert panel(client, person(is_staff=True)) == {}


def test_a_gallery_without_an_address_does_not_stop_the_home_page(client, home, person):
    """A page outside of every site has none."""
    PhotoUploadFactory()
    home.get_parent().add_child(instance=GalleryPage(title="Old", slug="old"))
    boss = person(is_staff=True)
    assert panel(client, boss) == {}

    gallery = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))

    assert panel(client, boss) == {
        "1 photo waits for your decision.": gallery.url + "moderation/"
    }


def test_a_cover_waits_with_its_page_and_not_with_the_photos(client, news, gallery):
    PhotoUploadFactory(page=draft(news, ClubUserFactory()))

    assert list(panel(client, ClubUserFactory(is_staff=True, is_superuser=True))) == [
        "1 contribution of the members waits for your decision."
    ]


def test_the_list_of_the_requests_has_only_those_that_wait(client, person):
    product = ProductFactory()
    waiting, done = ask(product), ask(product, status="approved")
    client.force_login(person("change_membershiprequest"))

    html = client.get(reverse("membership_requests:index") + "?status=pending").text

    assert reverse("membership_requests:edit", args=[waiting.pk]) in html
    assert reverse("membership_requests:edit", args=[done.pk]) not in html


# ── Which pages are contributions ─────────────────────────────────────────


@pytest.fixture()
def pages(home, news):
    """One page for each case. The names of those that wait say so."""
    member = ClubUserFactory()
    events = home.add_child(instance=EventsPage(title="Events", slug="events"))
    hub = home.add_child(instance=ContributionsPage(title="Contributions", slug="c"))
    start = timezone.now() + timedelta(days=9)

    def story(slug, owner=member, **fields):
        fields = {"contribution_type": "story", "slug": slug, **fields}
        return draft(hub, owner, ContributionPage, **fields)

    draft(news, member, slug="waits-news")
    draft(events, member, EventDetailPage, slug="waits-event", start_date=start)
    story("waits-story")
    # The staff status alone does not open the admin: this one used the public form.
    story("waits-moderator", owner=ClubUserFactory(is_staff=True))

    story("rejected", moderation_status="rejected")
    draft(home, member, GalleryPage, slug="not-a-contribution")
    draft(news, None, slug="of-nobody")
    draft(news, ClubUserFactory(is_staff=True, is_superuser=True), slug="of-the-staff")
    published = draft(news, member, slug="published")
    published.get_latest_revision().publish()
    offline = draft(news, member, slug="taken-offline")
    offline.get_latest_revision().publish()
    offline.refresh_from_db()
    offline.unpublish()
    scheduled = draft(news, member, slug="scheduled")
    scheduled.go_live_at = start
    scheduled.save_revision().publish()


def test_the_list_has_the_drafts_of_the_members_only(client, pages, person, home):
    editor = person(publishes=home)
    draft(Page.objects.get(slug="news"), editor, slug="of-an-editor")
    client.force_login(editor)

    answer = client.get(reverse("waiting_contributions"))

    assert answer.status_code == 200
    assert sorted(page.slug for page in answer.context["pages"]) == [
        "waits-event",
        "waits-moderator",
        "waits-news",
        "waits-story",
    ]
    for page in answer.context["pages"]:
        assert reverse("wagtailadmin_pages:edit", args=[page.pk]) in answer.text
    assert "4 contributions of the members wait for your decision." in panel(client, editor)


def test_the_list_is_for_who_can_publish(client, pages, person):
    for name in ("waiting_contributions", "waiting_contributions_results"):
        client.force_login(person())
        assert client.get(reverse(name)).status_code == 302
        client.force_login(person(publishes=Page.objects.get(slug="events")))
        answer = client.get(reverse(name))
        assert [page.slug for page in answer.context["pages"]] == ["waits-event"]


def test_a_translation_is_not_another_contribution(client, home, news):
    german = Locale.objects.create(language_code="de")
    for page in (home, news):
        page.copy_for_translation(german)
    page = draft(news, ClubUserFactory(), slug="a-ride")
    translation = page.copy_for_translation(german)
    assert (translation.owner, translation.live) == (page.owner, False)
    boss = ClubUserFactory(is_staff=True, is_superuser=True)

    assert [waiting.pk for waiting in waiting_contributions(boss)] == [page.pk]

    page.get_latest_revision().publish()
    assert not waiting_contributions(boss), "the staff have decided"


# ── Sent from the site by who can enter the admin ─────────────────────────

FORMS = {
    "story": {"contribution_type": "story", "title": "A ride", "body": "Text"},
    "news": {"title": "A ride", "intro": "Short", "body": "Text"},
    "event": {
        "title": "A ride",
        "intro": "Short",
        "body": "Text",
        "start_date": "2030-06-15T10:00",
    },
}


@pytest.fixture()
def hub(home, news):
    home.add_child(instance=EventsPage(title="Events", slug="events"))
    return home.add_child(instance=ContributionsPage(title="Contributions", slug="hub"))


@pytest.fixture()
def boss():
    """An administrator with a membership."""
    return ClubUserFactory(
        is_staff=True,
        is_superuser=True,
        membership_expiry=timezone.localdate() + timedelta(days=9),
    )


def send(client, hub, user, kind="story"):
    client.force_login(user)
    answer = client.post(f"{hub.url}submit/{kind}/", FORMS[kind])
    assert answer.status_code == 302, answer.context["form"].errors
    return Page.objects.get(title="A ride")


@pytest.mark.parametrize("kind", FORMS)
def test_what_an_administrator_sends_from_the_site_waits_too(client, hub, boss, kind):
    page = send(client, hub, boss, kind)

    listed = client.get(reverse("waiting_contributions")).context["pages"]

    assert [waiting.pk for waiting in listed] == [page.pk]
    assert "1 contribution of the members waits for your decision." in panel(client, boss)
    page.get_latest_revision().publish()
    assert not waiting_contributions(boss)


def test_what_is_written_in_the_admin_does_not_wait(client, hub, boss):
    client.force_login(boss)
    add = reverse("wagtailadmin_pages:add", args=["core", "contributionpage", hub.pk])
    body = {"body-count": "0", "title": "A ride", "slug": "a-ride", "contribution_type": "story"}
    client.post(add, {**body, "comments-TOTAL_FORMS": 0, "comments-INITIAL_FORMS": 0})
    written = Page.objects.get(title="A ride")
    assert (written.owner, written.live) == (boss, False)

    assert not waiting_contributions(boss)


def test_a_copy_made_in_the_admin_does_not_wait(client, hub, boss):
    page = send(client, hub, boss)
    page.specific.copy(update_attrs={"slug": "a-copy", "owner": boss}, user=boss)

    assert [waiting.pk for waiting in waiting_contributions(boss)] == [page.pk]


def test_who_enters_the_admin_later_has_still_sent_it(client, hub, boss, active_member):
    page = send(client, hub, active_member)
    active_member.is_superuser = True
    active_member.save()

    assert [waiting.pk for waiting in waiting_contributions(boss)] == [page.pk]


def test_the_history_of_the_page_says_where_it_comes_from(client, hub, boss):
    page = send(client, hub, boss)

    history = client.get(reverse("wagtailadmin_pages:history", args=[page.pk]))

    assert "Sent from the site" in history.text
