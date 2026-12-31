"""
Address of the public profile: a random code, never the username.

The username would tell who is behind a display name.
"""

import re
from datetime import timedelta
from html import unescape

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.forms import modelform_factory
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.members.models import MembersAreaPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

User = get_user_model()

CODE = re.compile(r"[0-9a-f]{16}")
UNKNOWN_CODE = "0123456789abcdef"
PASSWORD = "a-long-Password-81"


@pytest.fixture()
def area():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(instance=MembersAreaPage(title="Members", slug="members"))


@pytest.fixture()
def member(user_factory):
    return user_factory(
        username="mario.rossi.1980",
        display_name="Night Rider",
        public_profile=True,
        show_in_directory=True,
        card_status="active",
        membership_expiry=timezone.localdate() + timedelta(days=99),
    )


def address(area, member):
    return area.url + area.reverse_subpage("public_profile", args=[member.profile_code])


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def test_profile_opens_with_the_code(client, area, member):
    response = client.get(address(area, member))

    assert response.status_code == 200
    assert "Night Rider" in response.text
    assert member.username not in response.text


def test_directory_links_the_code(client, area, member, active_member):
    client.force_login(active_member)

    response = client.get(area.url + "directory/")

    assert response.text.count(f'href="{address(area, member)}"') == 2
    assert member.username not in response.text


def test_missing_profiles_all_answer_the_same(client, area, member, user_factory):
    private = user_factory(public_profile=False)
    disabled = user_factory(public_profile=True, is_active=False)
    user_factory(username=UNKNOWN_CODE, public_profile=True)
    paths = [
        member.username,
        "nobody",
        UNKNOWN_CODE,
        private.username,
        private.profile_code,
        disabled.profile_code,
        member.profile_code.upper() + "0",
    ]

    responses = [client.get(f"{area.url}{path}/") for path in paths]

    assert [response.status_code for response in responses] == [404] * len(paths)
    bodies = {
        response.text.replace(path, "")
        for path, response in zip(paths, responses, strict=True)
    }
    assert len(bodies) == 1


def test_no_other_route_can_take_a_code(area):
    def routes(path):
        return [r.name for r in area.get_subpage_urls() if r.resolve(path)]

    for code in ("0" * 16, "9" * 16, "f" * 16, User().profile_code):
        assert routes(f"{code}/") == ["public_profile"]
    for route in area.get_subpage_urls():
        if route.name not in ("public_profile", "landing_view"):
            args = [1234567890123456] if route.pattern.regex.groups else []
            assert "public_profile" not in routes(area.reverse_subpage(route.name, args))


# ---------------------------------------------------------------------------
# The code
# ---------------------------------------------------------------------------


def test_codes_are_random():
    codes = {User(username="same", card_number="1").profile_code for _ in range(500)}

    assert len(codes) == 500
    assert all(CODE.fullmatch(code) for code in codes)


def test_two_members_never_share_a_code(member, user_factory):
    with pytest.raises(IntegrityError), transaction.atomic():
        user_factory(profile_code=member.profile_code)


def sign_up(client):
    client.post(
        reverse("account_signup"),
        {
            "username": "grace",
            "email": "grace@example.com",
            "password1": PASSWORD,
            "password2": PASSWORD,
            "first_name": "Grace",
            "last_name": "Bianchi",
            "is_adult": "on",
            "profile_code": UNKNOWN_CODE,
        },
    )


def staff_adds_member(client):
    client.force_login(User.objects.create_superuser("boss", password=PASSWORD))
    client.post(
        reverse("clubusers:add"),
        {
            "username": "grace",
            "country": "IT",
            "aid_radius_km": "25",
            "digest_frequency": "daily",
            "is_active": "on",
            "profile_code": UNKNOWN_CODE,
        },
    )


@pytest.mark.parametrize(
    "create",
    [
        sign_up,
        staff_adds_member,
        lambda client: User(username="grace").save(),
        lambda client: User.objects.create_user("grace"),
        lambda client: User.objects.bulk_create([User(username="grace")]),
        lambda client: call_command(
            "createsuperuser", username="grace", email="g@example.com", interactive=False
        ),
    ],
    ids=["signup", "admin", "save", "create_user", "bulk_create", "createsuperuser"],
)
def test_every_new_member_gets_a_code(client, create):
    create(client)

    code = User.objects.get(username="grace").profile_code
    assert CODE.fullmatch(code)
    assert code != UNKNOWN_CODE


def test_saving_a_member_keeps_the_code(member):
    code = member.profile_code

    member.city = "Firenze"
    member.save(update_fields=["city"])
    stored = User.objects.get(pk=member.pk)
    stored.save()

    member.refresh_from_db()
    assert member.profile_code == code


def test_no_form_can_change_the_code(client, area, member):
    code = member.profile_code
    data = {
        "profile_code": UNKNOWN_CODE, "bio": "Hi", "country": "IT", "public_profile": "on",
    }  # fmt: skip
    client.force_login(member)
    for route in ("profile", "privacy"):
        client.post(f"{area.url}{route}/", data)

    member.refresh_from_db()
    assert (member.bio, member.public_profile) == ("Hi", True)
    assert member.profile_code == code
    assert "profile_code" not in modelform_factory(User, fields="__all__").base_fields


def test_staff_pages_do_not_show_the_code_or_the_password_hash(client, member, staff_user):
    staff_user.is_superuser = True
    staff_user.save()
    client.force_login(staff_user)
    member.set_password(PASSWORD)
    member.save()

    for view in ("clubusers:edit", "clubusers:inspect"):
        response = client.get(reverse(view, args=[member.pk]))
        assert member.username in response.text
        assert member.profile_code not in response.text
        assert member.password not in unescape(response.text)


# ---------------------------------------------------------------------------
# The migration
# ---------------------------------------------------------------------------


def test_migration_covers_old_members_and_the_old_code_still_running():
    before = [("members", "0010_alter_clubuser_address_alter_clubuser_aid_available_and_more")]
    after = [("members", "0011_clubuser_profile_code")]

    # The queued foreign key checks would block an ALTER TABLE; outside a test they
    # end with the request that saved the row. The switches of the site are saved
    # before this test begins, the members here below.
    def end_the_queued_checks():
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    end_the_queued_checks()
    MigrationExecutor(connection).migrate(before)
    executor = MigrationExecutor(connection)
    # The model as the previous version of the code knows it.
    OldUser = executor.loader.project_state(before).apps.get_model("members", "ClubUser")
    OldUser.objects.bulk_create(OldUser(username=f"old{n}") for n in range(50))
    end_the_queued_checks()
    executor.migrate(after)

    for n in range(50):
        OldUser.objects.create(username=f"gap{n}")
    late = OldUser.objects.get(username="gap0")
    late.city = "Firenze"
    late.save()

    NewUser = executor.loader.project_state(after).apps.get_model("members", "ClubUser")
    codes = list(NewUser.objects.values_list("profile_code", flat=True))
    assert len(codes) >= 100
    assert len(set(codes)) == len(codes)
    assert all(CODE.fullmatch(code) for code in codes)
