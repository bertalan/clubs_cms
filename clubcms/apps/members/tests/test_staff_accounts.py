"""Only an administrator changes the account of somebody who works in the admin."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.factories import ClubUserFactory, ProductFactory
from apps.members import deletion
from apps.members.models import ClubUser, DeletionRequest, MembershipRequest
from apps.members.tests.test_lost_updates import _what_a_browser_sends

pytestmark = pytest.mark.django_db

WHO = "only an administrator can change it"
NEW_PASSWORD = "Long-enough-for-4-rules"


def group(name, *codenames):
    made = Group.objects.create(name=name)
    made.permissions.set(Permission.objects.filter(codename__in=codenames))
    return made


@pytest.fixture(autouse=True)
def no_second_step(settings):
    settings.STAFF_TWO_STEP = "optional"


@pytest.fixture
def editors(db):
    return group("Only articles", "access_admin")


@pytest.fixture
def secretary(db):
    """Everything about the members, and nothing else."""
    person = ClubUserFactory(username="secretary")
    person.groups.add(
        group(
            "Secretary",
            "access_admin",
            "view_clubuser",
            "add_clubuser",
            "change_clubuser",
            "delete_clubuser",
            "export_clubuser",
            "change_membershiprequest",
        )
    )
    return person


def signed_in(person):
    browser = Client()
    browser.force_login(person)
    return browser


@pytest.fixture
def office(secretary):
    return signed_in(secretary)


@pytest.fixture
def boss(db):
    return signed_in(ClubUserFactory(username="boss", is_superuser=True))


CARD = {
    "card_number": "C-1",
    "membership_expiry": timezone.localdate() + timedelta(days=5),
    "membership_date": timezone.localdate() - timedelta(days=360),
}


@pytest.fixture
def account(editors, secretary):
    """Return a function that makes the account of each kind of person."""

    def make(kind, **fields):
        if kind == "own account":
            ClubUser.objects.filter(pk=secretary.pk).update(**CARD, **fields)
            return ClubUser.objects.get(pk=secretary.pk)
        flags = {
            "administrator": {"is_superuser": True},
            "former administrator": {"is_superuser": True, "is_active": False},
            "staff status": {"is_staff": True},
            "former editor": {"is_active": False},
        }
        person = ClubUserFactory(username="somebody", **CARD, **flags.get(kind, {}), **fields)
        if kind in ("editor", "former editor"):
            person.groups.add(editors)
        if kind == "permission of their own":
            person.user_permissions.add(Permission.objects.get(codename="access_admin"))
        return person

    return make


STAFF = [
    "administrator",
    "former administrator",
    "staff status",
    "editor",
    "former editor",
    "permission of their own",
    "own account",
]


def state(person):
    """All that the database knows about an account. None: it is not there."""
    row = ClubUser.objects.filter(pk=person.pk).values().first()
    if row is None:
        return None
    saved = ClubUser.objects.get(pk=person.pk)
    roles = [saved.groups, saved.user_permissions, saved.products]
    return row | {"m2m": [sorted(each.values_list("pk", flat=True)) for each in roles]}


# ---------------------------------------------------------------------------
# The doors: each one tries to change the account, and returns the answer
# ---------------------------------------------------------------------------


def _user_fields(person, **changes):
    fields = {
        "username": person.username,
        "email": "new@example.org",
        "first_name": "New",
        "last_name": "Name",
        "password1": NEW_PASSWORD,
        "password2": NEW_PASSWORD,
        "is_active": "on",
    }
    return fields | changes


def users_edit(browser, person):
    address = reverse("wagtailusers_users:edit", args=[person.pk])
    return browser.post(address, _user_fields(person), follow=True)


def users_copy(browser, person):
    address = reverse("wagtailusers_users:copy", args=[person.pk])
    return browser.post(address, _user_fields(person), follow=True)


def _member_fields(person):
    """What the page of the member sends, read by somebody who can open all of them."""
    reader = signed_in(ClubUserFactory(is_superuser=True))
    page = reader.get(reverse("clubusers:edit", args=[person.pk]))
    form = BeautifulSoup(page.content, "html.parser").find(id="id_username").find_parent("form")
    changes = {"username": "renamed", "email": "new@example.org", "first_name": "New"}
    return _what_a_browser_sends(form) | changes


def members_edit(browser, person):
    fields = _member_fields(person)
    return browser.post(reverse("clubusers:edit", args=[person.pk]), fields, follow=True)


def members_copy(browser, person):
    fields = _member_fields(person)
    return browser.post(reverse("clubusers:copy", args=[person.pk]), fields, follow=True)


def _bulk(browser, person, action, **fields):
    address = reverse("wagtail_bulk_action", args=["members", "clubuser", action])
    back = reverse("wagtailusers_users:index")
    return browser.post(f"{address}?id={person.pk}&next={back}", fields, follow=True)


def bulk_state(browser, person):
    return _bulk(browser, person, "set_active_state", mark_as_active=not person.is_active)


def bulk_delete(browser, person):
    return _bulk(browser, person, "delete")


def members_delete(browser, person):
    return browser.post(reverse("clubusers:delete", args=[person.pk]), follow=True)


def users_delete(browser, person):
    return browser.post(reverse("wagtailusers_users:delete", args=[person.pk]), follow=True)


def _card(browser, person, action, **status):
    if status:
        ClubUser.objects.filter(pk=person.pk).update(**status)
        person.refresh_from_db()
    fields = {"shown": person.card_as_shown, "force_new": "1", "reason": "Because"}
    address = reverse(f"members_{action}_card", args=[person.pk])
    return browser.post(address, fields, follow=True)


def card_issue(browser, person):
    return _card(browser, person, "issue")


def card_renew(browser, person):
    return _card(browser, person, "renew")


def card_suspend(browser, person):
    return _card(browser, person, "suspend")


def card_reactivate(browser, person):
    return _card(browser, person, "reactivate", card_status="suspended")


def card_terminate(browser, person):
    return _card(browser, person, "terminate")


def request_approve(browser, person):
    asked = MembershipRequest.objects.create(user=person, product=ProductFactory())
    return browser.post(reverse("members_approve_request", args=[asked.pk]), follow=True)


def request_deletion(browser, person):
    DeletionRequest.objects.create(user=person)
    return browser.post(reverse("members_deletion", args=[person.pk]), follow=True)


DOORS = [
    users_edit,
    users_copy,
    members_edit,
    members_copy,
    bulk_state,
    bulk_delete,
    members_delete,
    users_delete,
    card_issue,
    card_renew,
    card_suspend,
    card_reactivate,
    card_terminate,
    request_approve,
]
# These pages change only what the person has already: a copy is a new account.
ON_A_MEMBER = [door for door in DOORS if door not in (users_copy, members_copy)]


def try_the_door(door, browser, person):
    """Returns the account before, the account after, and what the person reads."""
    if door is card_reactivate:
        ClubUser.objects.filter(pk=person.pk).update(card_status="suspended")
    before = state(person)
    answer = door(browser, person)
    return before, state(person), BeautifulSoup(answer.content, "html.parser").get_text(" ")


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize("kind", STAFF)
def test_the_account_of_somebody_of_the_staff_stays_as_it_is(account, office, door, kind):
    person = account(kind)

    before, after, _text = try_the_door(door, office, person)

    assert after == before


# The bulk pages list the accounts that stay, and the rest has a message.
@pytest.mark.parametrize("door", [d for d in DOORS if d not in (bulk_state, bulk_delete)])
@pytest.mark.parametrize("kind", ["administrator", "editor"])
def test_the_person_reads_who_can_do_it(account, office, door, kind):
    _before, _after, text = try_the_door(door, office, account(kind))

    assert WHO in text


@pytest.mark.parametrize("action", ["set_active_state", "delete", "assign_role"])
def test_the_page_for_many_accounts_says_who_can_do_it(account, office, action):
    person = account("editor")
    address = reverse("wagtail_bulk_action", args=["members", "clubuser", action])

    page = office.get(f"{address}?id={person.pk}").text

    assert "nly an administrator" in page


def test_the_page_about_the_own_account_says_where_to_change_it(account, office):
    page = office.get(reverse("clubusers:edit", args=[account("own account").pk]), follow=True)

    assert "in the menu with your name" in page.text


@pytest.mark.parametrize("name", ["clubusers", "wagtailusers_users"])
@pytest.mark.parametrize("view", ["edit", "copy", "delete"])
def test_the_page_does_not_open_either(account, office, name, view):
    person = account("administrator")

    answer = office.get(reverse(f"{name}:{view}", args=[person.pk]))

    assert answer.status_code == 302


@pytest.mark.parametrize("door", ON_A_MEMBER)
def test_whoever_keeps_the_members_still_changes_a_member(account, office, door):
    person = account("member")

    before, after, text = try_the_door(door, office, person)

    assert after != before
    assert WHO not in text


def test_whoever_keeps_the_members_still_writes_a_password_for_a_member(account, office):
    person = account("member")

    users_edit(office, person)

    person.refresh_from_db()
    assert person.check_password(NEW_PASSWORD)


@pytest.mark.parametrize("door", ON_A_MEMBER)
@pytest.mark.parametrize("kind", ["administrator", "staff status", "editor", "former editor"])
def test_an_administrator_still_changes_everybody(account, boss, door, kind):
    before, after, text = try_the_door(door, boss, account(kind))

    assert after != before
    assert WHO not in text


def test_everybody_still_changes_their_own_account_page(office, secretary):
    address = reverse("wagtailadmin_account")
    form = BeautifulSoup(office.get(address).content, "html.parser").select_one("main form")
    fields = _what_a_browser_sends(form)
    [name] = [name for name in fields if name.endswith("first_name")]

    office.post(address, fields | {name: "Renata"})

    secretary.refresh_from_db()
    assert secretary.first_name == "Renata"


# ---------------------------------------------------------------------------
# The roles
# ---------------------------------------------------------------------------


@pytest.fixture
def roles(editors):
    access = Permission.objects.get(codename="access_admin")
    return {
        "is_superuser": "on",
        "is_staff": "on",
        "groups": [editors.pk],
        "user_permissions": [access.pk],
    }


def has_no_role(person):
    saved = ClubUser.objects.get(pk=person.pk)
    return not (
        saved.is_superuser
        or saved.is_staff
        or saved.groups.exists()
        or saved.user_permissions.exists()
    )


@pytest.mark.parametrize("name", ["wagtailusers_users", "clubusers"])
def test_a_role_that_is_not_on_the_page_is_ignored_for_a_member(account, office, roles, name):
    person = account("member")
    fields = _user_fields(person) if name == "wagtailusers_users" else _member_fields(person)

    answer = office.post(reverse(f"{name}:edit", args=[person.pk]), fields | roles)

    assert answer.status_code == 302
    person.refresh_from_db()
    assert person.first_name == "New"
    assert has_no_role(person)


@pytest.mark.parametrize("name", ["wagtailusers_users", "clubusers"])
def test_a_role_that_is_not_on_the_page_is_ignored_for_a_new_account(
    account, office, roles, name
):
    model = account("member")
    fields = _user_fields(model) if name == "wagtailusers_users" else _member_fields(model)

    answer = office.post(reverse(f"{name}:add"), fields | roles | {"username": "newcomer"})

    assert answer.status_code == 302
    assert has_no_role(ClubUser.objects.get(username="newcomer"))


def test_whoever_keeps_the_members_does_not_give_a_role_to_many(account, office, editors):
    person = account("member")

    _bulk(office, person, "assign_role", role=editors.pk)

    assert has_no_role(person)


def boxes(browser, address):
    page = BeautifulSoup(browser.get(address).content, "html.parser")
    names = {field["name"] for field in page.select("[name]")}
    return names & {"is_superuser", "is_staff", "groups", "user_permissions"}


def test_only_an_administrator_sees_the_roles(account, office, boss):
    person = account("member")
    pages = [
        reverse("wagtailusers_users:add"),
        reverse("wagtailusers_users:edit", args=[person.pk]),
    ]
    for address in pages:
        assert boxes(office, address) == set()
        assert "nly an administrator" in office.get(address).text
        assert boxes(boss, address) == {"is_superuser", "groups"}


def test_the_page_without_roles_has_the_fields_in_order(account, office):
    page = office.get(reverse("wagtailusers_users:edit", args=[account("member").pk]))
    soup = BeautifulSoup(page.content, "html.parser")
    form = soup.find(id="id_username").find_parent("form")

    names = [field["name"] for field in form.select("[name]")]

    assert [name for name in names if name != "csrfmiddlewaretoken"] == [
        "username",
        "email",
        "first_name",
        "last_name",
        "password1",
        "password2",
        "is_active",
    ]


@pytest.mark.parametrize("new", [True, False])
def test_an_administrator_still_gives_the_roles(account, boss, editors, new):
    person = account("member")
    roles = {"is_superuser": "on", "groups": [editors.pk]}
    username = "newcomer" if new else person.username
    fields = _user_fields(person, username=username, **roles)
    add, edit = (
        reverse("wagtailusers_users:add"),
        reverse("wagtailusers_users:edit", args=[person.pk]),
    )

    boss.post(add if new else edit, fields)

    saved = ClubUser.objects.get(username=username)
    assert saved.is_superuser
    assert list(saved.groups.all()) == [editors]
    assert saved.check_password(NEW_PASSWORD)


def test_an_administrator_still_gives_a_role_to_many(account, boss, editors):
    person = account("member")

    _bulk(boss, person, "assign_role", role=editors.pk)

    assert list(person.groups.all()) == [editors]


def test_an_administrator_takes_the_role_away_before_a_requested_deletion(account, boss):
    person = account("editor")

    text = request_deletion(boss, person).text

    assert "First take its role away" in text
    assert state(person)


# ---------------------------------------------------------------------------
# Pages that were closed already
# ---------------------------------------------------------------------------


def test_the_groups_and_the_other_admin_stay_closed(account, office, secretary, editors):
    person = account("member")
    ClubUser.objects.filter(pk=secretary.pk).update(is_staff=True)
    pages = [
        reverse("wagtailusers_groups:index"),
        reverse("wagtailusers_groups:edit", args=[editors.pk]),
        reverse("members_reset_two_step", args=[person.pk]),
    ]
    for address in pages:
        assert office.get(address).url == reverse("wagtailadmin_home")
    assert not admin.site.is_registered(ClubUser)
    for address in ("/django-admin/auth/group/", "/django-admin/account/emailaddress/"):
        assert office.get(address).status_code == 403


def test_the_deletion_itself_asks_who_it_is(account, secretary):
    """Also for a page that forgets to ask."""
    person = account("editor")

    with pytest.raises(deletion.NotDeleted):
        deletion.delete(person.pk, by=secretary)

    assert state(person)
