"""The member directory is for active members and staff."""

from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage

pytestmark = pytest.mark.django_db


@pytest.fixture()
def area():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(instance=MembersAreaPage(title="Members", slug="members"))


@pytest.fixture()
def listed():
    return ClubUserFactory(
        display_name="Night Rider",
        first_name="Mario",
        last_name="Bianchi",
        city="Lecco",
        show_in_directory=True,
        show_real_name_to_members=True,
        public_profile=True,
        card_status="active",
        membership_expiry=timezone.localdate() + timedelta(days=99),
    )


def directory(client, area, user, **params):
    client.force_login(user)
    return client.get(area.url + "directory/", params)


OUTSIDERS = {
    "never a member": {"membership_expiry": None},
    "expired": {"card_status": "active", "membership_expiry": timezone.localdate() - timedelta(days=1)},
    "suspended": {
        "card_status": "suspended",
        "membership_expiry": timezone.localdate() + timedelta(days=99),
    },
}


@pytest.mark.parametrize("fields", OUTSIDERS.values(), ids=OUTSIDERS)
def test_who_is_not_an_active_member_reads_why(client, area, listed, fields):
    # Being in the directory gives no right to read it.
    user = ClubUserFactory(show_in_directory=True, **fields)

    for params in ({}, {"page": 1}):
        response = directory(client, area, user, **params)

        assert response.status_code == 403
        assert "only active members can see" in response.text
        assert f'href="{area.url}card/"' in response.text
        for private in ("Night Rider", "Mario", "Lecco", listed.profile_code):
            assert private not in response.text
        assert "members" not in response.context_data


def test_active_members_and_staff_see_the_directory(
    client, area, listed, active_member, staff_user
):
    member_page = directory(client, area, active_member)
    staff_page = directory(client, area, staff_user)

    assert member_page.status_code == staff_page.status_code == 200
    assert "Mario Bianchi" in member_page.text
    assert "Mario Bianchi (Night Rider)" in staff_page.text


def test_a_visitor_goes_to_the_login(client, area, listed):
    response = client.get(area.url + "directory/")

    assert response.status_code == 302
    assert "login" in response.url


def test_only_who_can_open_the_directory_gets_the_links(
    client, area, listed, active_member, staff_user, inactive_user
):
    link = f'{area.url}directory/"'
    profile = area.url + area.reverse_subpage(
        "public_profile", args=[listed.profile_code]
    )

    # Public profile: the member's own choice, open to everyone.
    visitor = client.get(profile)
    assert visitor.status_code == 200
    assert "Night Rider" in visitor.text
    assert link not in visitor.text

    for user, links in ((inactive_user, 0), (active_member, 2), (staff_user, 2)):
        client.force_login(user)
        assert client.get(profile).text.count(link) == links  # menu and profile


@pytest.mark.parametrize("fields", OUTSIDERS.values(), ids=OUTSIDERS)
def test_who_is_not_an_active_member_is_not_listed(
    client, area, listed, staff_user, fields
):
    member = ClubUserFactory(display_name="Old Rider", show_in_directory=True, **fields)

    text = directory(client, area, staff_user).text
    assert "Night Rider" in text
    assert "Old Rider" not in text

    # The choice is kept: a renewal brings the member back.
    member.card_status = "active"
    member.membership_expiry = timezone.localdate()
    member.save()

    assert "Old Rider" in directory(client, area, staff_user).text
