"""The two phone numbers of the profile: another member calls them on the road."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage

pytestmark = pytest.mark.django_db

DATA = {"first_name": "Ada", "last_name": "Rossi", "country": "IT"}


@pytest.fixture
def member():
    return ClubUserFactory(mobile="+39 333 000001")


@pytest.fixture
def save(client, member):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    client.force_login(member)
    return lambda **changes: client.post(area.url + "profile/", DATA | changes)


@pytest.mark.parametrize("field", ["phone", "mobile"])
def test_a_text_is_not_a_phone_number(save, member, field):
    page = save(**{field: "abc"})

    member.refresh_from_db()
    assert member.mobile == "+39 333 000001"
    soup = BeautifulSoup(page.content, "html.parser")
    assert soup.find(id=f"id_{field}")["aria-invalid"] == "true"
    assert "Write a phone number" in soup.find(id=f"id_{field}_error").get_text()


def test_a_number_with_a_prefix_and_an_extension_is_saved_as_it_is(save, member):
    assert save(phone="(+39) 0341 123456 int. 12", mobile="").status_code == 302

    member.refresh_from_db()
    assert (member.phone, member.mobile) == ("(+39) 0341 123456 int. 12", "")
