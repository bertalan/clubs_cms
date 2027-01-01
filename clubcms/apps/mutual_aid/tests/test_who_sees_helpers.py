"""Everybody can open an account: only active members and staff read who offers help."""

from datetime import date, timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from django.utils.formats import date_format
from wagtail.models import Page

from apps.factories import AidRequestFactory, ClubUserFactory
from apps.mutual_aid.models import AidPrivacySettings, AidRequest, MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.website.models import MembershipPlansPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

NEXT_YEAR = timezone.localdate() + timedelta(days=365)
NOT_MEMBERS = [
    {"membership_expiry": None},
    {"membership_expiry": date(2020, 1, 1)},
    {"membership_expiry": NEXT_YEAR, "card_status": "suspended"},
    {"membership_expiry": NEXT_YEAR, "card_status": "terminated"},
    # Offered help when the membership was valid.
    {"membership_expiry": date(2020, 1, 1), "aid_available": True, "aid_location_city": "Pisa"},
]
SECRETS = ["AdaRider", "Bergamo", "Speaks German", "+39 333 111222"]


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="who-sees-helpers")
    )


@pytest.fixture
def helper():
    """Shares everything that a helper can share."""
    [helper] = add_helpers(
        1, display_name="AdaRider", aid_notes="Speaks German", mobile="+39 333 111222"
    )
    shares = [f.name for f in AidPrivacySettings._meta.fields if f.name.startswith("show_")]
    AidPrivacySettings.objects.create(user=helper, **dict.fromkeys(shares, True))
    return helper


def addresses(page, helper):
    """Every address of the page: a new route enters these tests by itself."""
    request = helper.aid_requests_received.first() or AidRequestFactory(
        helper=helper, requester_name="AdaRider", location="Bergamo", requester_phone="+39 333 111222"
    )
    return {
        route.name: page.url + page.reverse_subpage(
            route.name,
            kwargs={"pk": request.pk if route.name == "aid_request" else helper.pk}
            if route.pattern.regex.groupindex else None,
        )
        for route in page.get_subpage_urls()
    }


@pytest.mark.parametrize("fields", NOT_MEMBERS)
def test_no_address_tells_who_is_not_a_member_about_the_helpers(client, aid_page, helper, fields):
    client.force_login(ClubUserFactory(**fields))
    urls = addresses(aid_page, helper)
    assert set(urls) >= {"map_view", "helper_detail", "contact_form", "helpers_api"}
    near = {"lat": "45.69", "lng": "9.67", "radius": "50"}

    for name, url in urls.items():
        for answer in (
            client.get(url, follow=True),
            client.get(url, near, follow=True),
            client.post(url, near, follow=True),
        ):
            assert not [secret for secret in SECRETS if secret in answer.text], name

    assert AidRequest.objects.count() == 1, "only the one of addresses()"


@pytest.mark.parametrize("fields", NOT_MEMBERS)
def test_who_is_not_a_member_arrives_at_the_open_form(client, aid_page, helper, fields):
    client.force_login(ClubUserFactory(**fields))
    urls = addresses(aid_page, helper)

    for name in ("map_view", "helper_detail"):
        assert client.get(urls[name], follow=True).redirect_chain == [(urls["ask_for_help"], 302)]
    for name in ("contact_form", "helpers_api"):
        assert client.get(urls[name]).status_code == 403


def test_an_expired_member_reads_why_there_is_no_map(client, aid_page):
    day = date(2020, 1, 1)
    plans = Page.objects.get(depth=2).add_child(
        instance=MembershipPlansPage(title="Join", slug="plans")
    )
    client.force_login(ClubUserFactory(membership_expiry=day))

    reason = BeautifulSoup(client.get(aid_page.url, follow=True).content, "html.parser").select(
        "main .refusal"
    )

    assert len(reason) == 1
    assert reason[0].p.get_text(strip=True) == (
        "Only members with an active membership can see who can help near you. "
        f"Your membership expired on {date_format(day)}."
    )
    assert [(link.get_text(strip=True), link["href"]) for link in reason[0].select("a")] == [
        ("Renew this membership", plans.url)
    ]


@pytest.mark.parametrize("fields", [None, {"membership_expiry": NEXT_YEAR}, {"is_staff": True}])
def test_the_others_read_no_reason(client, aid_page, fields):
    """A visitor is asked to log in, and who sees the map has the link to it."""
    if fields:
        client.force_login(ClubUserFactory(**fields))

    page = client.get(aid_page.url + aid_page.reverse_subpage("ask_for_help"))

    assert 'class="message message--info refusal"' not in page.text
    assert ("Log in to see who can help near you" in page.text) is (fields is None)
    assert ("See who can help near you" in page.text) is (fields is not None)


def test_the_page_of_a_helper_does_not_tell_whether_they_exist(client, aid_page, helper):
    client.force_login(ClubUserFactory())
    urls = addresses(aid_page, helper)
    of_nobody = urls["helper_detail"].replace(f"/{helper.pk}/", "/999999/")

    assert client.get(of_nobody).url == client.get(urls["helper_detail"]).url


@pytest.mark.parametrize("fields", [
    {"membership_expiry": timezone.localdate()},
    {"membership_expiry": None, "is_staff": True},
])  # fmt: skip
def test_members_and_staff_still_find_the_helpers(client, aid_page, helper, fields):
    client.force_login(ClubUserFactory(**fields))
    urls = addresses(aid_page, helper)

    for name in ("map_view", "helper_detail", "contact_form", "helpers_api"):
        page = client.get(urls[name])
        assert page.status_code == 200
        assert "AdaRider" in page.text, name
