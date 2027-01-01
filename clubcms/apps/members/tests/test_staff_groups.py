"""Only an administrator changes a group: what a group may do, its people may do."""

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse
from wagtail.models import Collection, GroupCollectionPermission, GroupPagePermission, Page

from apps.factories import ClubUserFactory
from apps.members.models import ClubUser
from apps.members.tests.test_lost_updates import _what_a_browser_sends

pytestmark = pytest.mark.django_db

WHO = "nly an administrator can change a group"
GROUPS = ("access_admin", "view_group", "add_group", "change_group", "delete_group")


@pytest.fixture(autouse=True)
def no_second_step(settings):
    settings.STAFF_TWO_STEP = "optional"


def group(name, *codenames):
    made = Group.objects.create(name=name)
    made.permissions.set(Permission.objects.filter(codename__in=codenames))
    return made


def signed_in(person):
    browser = Client()
    browser.force_login(person)
    return browser


@pytest.fixture
def own(db):
    return group("Keepers of the groups", *GROUPS)


@pytest.fixture
def keeper(own):
    """Everything about the groups, in both admins, and nothing else."""
    person = ClubUserFactory(username="keeper", is_staff=True)
    person.groups.add(own)
    return person


@pytest.fixture
def boss(db):
    return ClubUserFactory(username="boss", is_superuser=True, is_staff=True)


def state():
    """What every group may do, and who is in it."""
    return {
        each.name: (
            sorted(each.permissions.values_list("codename", flat=True)),
            sorted(each.page_permissions.values_list("page", "permission__codename")),
            sorted(each.collection_permissions.values_list("collection", "permission__codename")),
            sorted(each.user_set.values_list("username", flat=True)),
        )
        for each in Group.objects.all()
    }


# ---------------------------------------------------------------------------
# The doors: each one tries to give one more permission
# ---------------------------------------------------------------------------


def _permission(codename):
    return str(Permission.objects.get(codename=codename).pk)


def _fields_of(made):
    """What the page of the group sends, read by somebody who can open it."""
    reader = signed_in(ClubUserFactory(is_superuser=True))
    address = (
        reverse("wagtailusers_groups:edit", args=[made.pk])
        if made
        else reverse("wagtailusers_groups:add")
    )
    page = BeautifulSoup(reader.get(address).content, "html.parser")
    return _what_a_browser_sends(page.find(id="id_name").find_parent("form"))


def permission(browser, made):
    fields = _fields_of(made)
    fields["permissions"] = [*fields.get("permissions", []), _permission("change_clubuser")]
    address = reverse("wagtailusers_groups:edit", args=[made.pk])
    return browser.post(address, fields, follow=True)


def pages(browser, made):
    extra = {
        "page_permissions-TOTAL_FORMS": "1",
        "page_permissions-0-page": str(Page.objects.get(depth=1).pk),
        "page_permissions-0-permissions": ["publish_page"],
    }
    address = reverse("wagtailusers_groups:edit", args=[made.pk])
    return browser.post(address, _fields_of(made) | extra, follow=True)


def images(browser, made):
    extra = {
        "image_permissions-TOTAL_FORMS": "1",
        "image_permissions-0-collection": str(Collection.objects.get(depth=1).pk),
        "image_permissions-0-permissions": [_permission("change_image")],
    }
    address = reverse("wagtailusers_groups:edit", args=[made.pk])
    return browser.post(address, _fields_of(made) | extra, follow=True)


def other_admin(browser, made):
    fields = {"name": made.name, "permissions": [_permission("change_clubuser")]}
    return browser.post(f"/django-admin/auth/group/{made.pk}/change/", fields, follow=True)


CHANGES = [permission, pages, images, other_admin]


def new_group(browser):
    fields = _fields_of(None) | {"name": "New", "permissions": [_permission("change_clubuser")]}
    return browser.post(reverse("wagtailusers_groups:add"), fields, follow=True)


def new_group_in_the_other_admin(browser):
    fields = {"name": "New", "permissions": [_permission("change_clubuser")]}
    return browser.post("/django-admin/auth/group/add/", fields, follow=True)


@pytest.mark.parametrize("door", CHANGES)
def test_nobody_widens_their_own_group(keeper, own, door):
    before = state()

    door(signed_in(keeper), own)

    assert state() == before
    assert not ClubUser.objects.get(pk=keeper.pk).has_perm("members.change_clubuser")


@pytest.mark.parametrize("door", CHANGES)
def test_nobody_widens_the_group_of_somebody_else(keeper, door):
    other = group("Photographers")
    ClubUserFactory(username="friend").groups.add(other)
    before = state()

    door(signed_in(keeper), other)

    assert state() == before


@pytest.mark.parametrize("door", [new_group, new_group_in_the_other_admin])
def test_nobody_makes_a_group_that_can_do_more(keeper, door):
    before = state()

    door(signed_in(keeper))

    assert state() == before


@pytest.mark.parametrize("admin", ["wagtail", "django"])
def test_nobody_takes_the_rights_of_a_colleague_away(keeper, admin):
    other = group("Editors of the news", "access_admin")
    addresses = {
        "wagtail": reverse("wagtailusers_groups:delete", args=[other.pk]),
        "django": f"/django-admin/auth/group/{other.pk}/delete/",
    }
    before = state()

    signed_in(keeper).post(addresses[admin], {"post": "yes"}, follow=True)

    assert state() == before


def test_the_page_does_not_open_either_and_says_who_can(keeper, own):
    browser = signed_in(keeper)
    for address in (
        reverse("wagtailusers_groups:add"),
        reverse("wagtailusers_groups:edit", args=[own.pk]),
        reverse("wagtailusers_groups:delete", args=[own.pk]),
    ):
        answer = browser.get(address, follow=True)

        assert answer.redirect_chain == [(reverse("wagtailusers_groups:index"), 302)]
        assert WHO in answer.text


def test_the_list_has_the_button_only_for_an_administrator(keeper, own, boss):
    address = reverse("wagtailusers_groups:index")

    def links(person):
        page = BeautifulSoup(signed_in(person).get(address).content, "html.parser")
        return {link["href"] for link in page.select("a[href]")}

    assert reverse("wagtailusers_groups:add") not in links(keeper)
    assert reverse("wagtailusers_groups:add") in links(boss)
    assert own.name in signed_in(keeper).get(address).text


def test_the_other_admin_still_shows_the_group(keeper, own):
    browser = signed_in(keeper)

    assert browser.get(f"/django-admin/auth/group/{own.pk}/change/").status_code == 200
    assert browser.get("/django-admin/auth/group/add/").status_code == 403
    assert browser.get(f"/django-admin/auth/group/{own.pk}/delete/").status_code == 403


@pytest.mark.parametrize("door", CHANGES)
def test_an_administrator_still_changes_a_group(boss, own, door):
    before = state()

    door(signed_in(boss), own)

    assert state() != before


@pytest.mark.parametrize("door", [new_group, new_group_in_the_other_admin])
def test_an_administrator_still_makes_and_deletes_a_group(boss, door):
    browser = signed_in(boss)

    door(browser)

    made = Group.objects.get(name="New")
    browser.post(reverse("wagtailusers_groups:delete", args=[made.pk]))
    assert not Group.objects.filter(name="New").exists()


def test_nobody_joins_another_group(keeper):
    """With the pages about the accounts too."""
    keeper.user_permissions.set(
        Permission.objects.filter(codename__in=["change_clubuser", "view_clubuser"])
    )
    other = group("Everything", "delete_clubuser")
    browser = signed_in(keeper)
    fields = {"username": "keeper", "email": "k@example.org", "is_active": "on"}
    fields |= {"first_name": "K", "last_name": "K", "groups": [other.pk]}
    before = state()

    browser.post(reverse("wagtailusers_users:edit", args=[keeper.pk]), fields)
    browser.post(reverse("clubusers:edit", args=[keeper.pk]), fields)
    bulk = reverse("wagtail_bulk_action", args=["members", "clubuser", "assign_role"])
    browser.post(
        f"{bulk}?id={keeper.pk}&next={reverse('wagtailusers_users:index')}", {"role": other.pk}
    )

    assert state() == before
