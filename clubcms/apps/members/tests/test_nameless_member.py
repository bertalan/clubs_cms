"""A member who has not written a name is shown with a neutral label."""

import re
from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage

pytestmark = pytest.mark.django_db


def nameless(**fields):
    return ClubUserFactory(
        username="secret_username",
        email="secret@example.org",
        card_number="SECRET-1",
        show_in_directory=True,
        card_status="active",
        membership_expiry=timezone.localdate() + timedelta(days=99),
        **{"first_name": "", "last_name": "", "display_name": "", **fields},
    )


@pytest.fixture(params=["member", "staff"])
def viewer(request, active_member, staff_user):
    return active_member if request.param == "member" else staff_user


@pytest.mark.parametrize("real_name", [True, False])
def test_directory_shows_a_neutral_label(client, viewer, real_name):
    nameless(show_real_name_to_members=real_name)
    home = Page.objects.filter(depth=2).first()
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="area"))
    client.force_login(viewer)

    html = client.get(area.url + "directory/").content.decode()

    names = re.findall(r'class="member-card__name">(.*?)</h3>', html, re.S)
    assert "Member" in [re.sub(r"<[^>]+>", "", name).strip() for name in names]
    assert "secret" not in html.lower()


def test_label_is_translated(client):
    member = nameless()

    client.get("/it/")

    assert member.get_visible_name() == "Socio"


def test_display_name_is_used_when_the_real_name_is_empty(viewer):
    member = nameless(display_name="Nick", show_real_name_to_members=True)

    assert member.get_visible_name(viewer=viewer) == "Nick"
    assert member.get_visible_name() == "Nick"
