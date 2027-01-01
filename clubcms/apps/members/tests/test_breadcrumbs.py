"""Each page of the members area has its own entry in the breadcrumb, after the area."""

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembersAreaPage, MembershipRequest

pytestmark = pytest.mark.django_db


@pytest.fixture
def area():
    home = Page.objects.get(depth=2)
    return home.add_child(instance=MembersAreaPage(title="Members", slug="members-x"))


@pytest.fixture
def member():
    return ClubUserFactory(
        first_name="Ada",
        display_name="Tom & Ada",
        card_number="C-1",
        membership_expiry=timezone.localdate(),
        public_profile=True,
        aid_available=True,
        aid_location_city="Bergamo",
    )


def trail_of(response):
    """The entries of the breadcrumb and the title of the page."""
    soup = BeautifulSoup(response.content, "html.parser")
    entries = [
        (
            item.select_one("[itemprop=name]").get_text(strip=True),
            (item.select_one("a") or {}).get("href"),
            item.select_one("meta")["content"],
            item.get("aria-current"),
        )
        for item in soup.select(".breadcrumbs__item")
    ]
    return entries, soup.select_one("main h1, h1").get_text(strip=True)


def expected(area, title):
    return [
        ("Home", "/en/", "1", None),
        ("Members", area.url, "2", None),
        (title, None, "3", "page"),
    ]


@pytest.mark.parametrize(
    "address, title",
    [
        ("card/", "Membership Card"),
        ("profile/", "My Profile"),
        ("privacy/", "Privacy Settings"),
        ("aid/", "Mutual Aid Availability"),
        ("directory/", "Member Directory"),
        ("membership-requests/", "My Membership Requests"),
        ("membership-request/{product}/", "Request Membership"),
        ("request/{request}/", "Request Detail"),
        ("notifications/preferences/", "Notification Preferences"),
        ("{profile}/", "Tom & Ada"),
    ],
)
def test_the_page_is_the_last_entry(all_functions_on, client, area, member, address, title):
    asked = MembershipRequest.objects.create(
        user=member, product=ProductFactory(), status="rejected"
    )
    address = address.format(
        product=ProductFactory().pk, request=asked.pk, profile=member.profile_code
    )
    client.force_login(member)

    response = client.get(area.url + address)

    assert response.status_code == 200
    assert trail_of(response) == (expected(area, title), title)


def test_the_page_is_the_last_entry_when_it_is_closed(client, area, member, switch):
    switch(mutual_aid_enabled=False)
    client.force_login(member)
    aid = client.get(f"{area.url}aid/")
    client.force_login(ClubUserFactory())
    directory = client.get(f"{area.url}directory/")

    assert "account/aid_off.html" in [template.name for template in aid.templates]
    assert directory.status_code == 403
    for response, title in ((aid, "Mutual Aid Availability"), (directory, "Member Directory")):
        assert trail_of(response) == (expected(area, title), title)
