"""The list of the helpers and the map are about towns: a helper without one is in neither."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import ClubUser, MembersAreaPage
from apps.members.tests.test_lost_updates import _what_a_browser_sends
from apps.mutual_aid.models import MutualAidPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

MISSING = "write your town in the City field"
OFFER = {"aid_available": "on", "aid_radius_km": 25, "aid_location_city": "Lecco"}


@pytest.fixture
def own_page():
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    return area.url + "aid/"


@pytest.fixture
def helpers_page():
    page = MutualAidPage(title="Roadside help", slug="aid")
    return Page.objects.get(depth=2).add_child(instance=page)


@pytest.fixture
def member(client):
    person = ClubUserFactory(membership_expiry=timezone.localdate(), aid_location_city="Como")
    client.force_login(person)
    return person


def read(response):
    return BeautifulSoup(response.content, "html.parser")


@pytest.mark.parametrize("coordinates", ["", "45.9005,9.4120"])
@pytest.mark.parametrize("city", ["", "   "])
def test_an_offer_without_a_town_is_not_saved(client, own_page, member, city, coordinates):
    sent = OFFER | {"aid_location_city": city, "aid_coordinates": coordinates}

    page = read(client.post(own_page, sent))

    field = page.find(id="id_aid_location_city")
    assert field["aria-invalid"] == "true"
    described = [page.find(id=name).get_text() for name in field["aria-describedby"].split()]
    assert any(MISSING in text for text in described)
    member.refresh_from_db()
    assert (member.aid_available, member.aid_location_city) == (False, "Como")


def test_who_does_not_offer_help_needs_no_town(client, own_page, member):
    sent = OFFER | {"aid_available": "", "aid_location_city": ""}

    answer = client.post(own_page, sent)

    assert answer.status_code == 302
    member.refresh_from_db()
    assert member.aid_location_city == ""


def test_an_offer_with_a_town_is_in_the_list(client, own_page, helpers_page, member):
    client.post(own_page, OFFER)

    assert "Lecco" in client.get(helpers_page.url).text


@pytest.mark.parametrize(
    "available, city, is_told", [(True, "", True), (True, "Lecco", False), (False, "", False)]
)
def test_the_page_tells_a_helper_what_is_missing(
    client, own_page, member, available, city, is_told
):
    type(member).objects.filter(pk=member.pk).update(
        aid_available=available, aid_location_city=city
    )

    page = read(client.get(own_page))

    notices = [notice.get_text() for notice in page.select(".alert-warning")]
    assert any(MISSING in text for text in notices) is is_told


def test_the_missing_town_is_said_once_after_an_error(client, own_page, member):
    type(member).objects.filter(pk=member.pk).update(aid_available=True, aid_location_city="")

    page = read(client.post(own_page, OFFER | {"aid_location_city": ""}))

    assert not page.select(".alert-warning")


# ---------------------------------------------------------------------------
# The same rule when staff write it
# ---------------------------------------------------------------------------


@pytest.fixture
def staff_save(admin_client):
    """Open the page of a member, let ``meanwhile`` happen, and save it with these changes."""

    def save(member, meanwhile=None, **written):
        address = reverse("clubusers:edit", args=[member.pk])
        page = BeautifulSoup(admin_client.get(address).content, "html.parser")
        shown = _what_a_browser_sends(page.find(id="id_username").find_parent("form"))
        if meanwhile:
            ClubUser.objects.filter(pk=member.pk).update(**meanwhile)
        for name in [name for name, value in written.items() if value is None]:
            shown.pop(name, None)
            del written[name]
        answer = admin_client.post(address, shown | written)
        member.refresh_from_db()
        if answer.status_code == 302:
            return {}
        return {name: texts[0] for name, texts in answer.context["form"].errors.items()}

    return save


def test_staff_read_that_a_helper_needs_a_town(staff_save):
    member = ClubUserFactory()

    errors = staff_save(member, aid_available="on")

    assert list(errors) == ["aid_location_city"]
    assert "neither in the list of the helpers nor on the map" in errors["aid_location_city"]
    assert not member.aid_available


def test_staff_cannot_empty_the_town_of_a_helper(staff_save):
    member = ClubUserFactory(aid_available=True, aid_location_city="Lecco")

    assert list(staff_save(member, aid_location_city="")) == ["aid_location_city"]
    assert staff_save(member, aid_location_city="", aid_available=None) == {}
    assert (member.aid_available, member.aid_location_city) == (False, "")


def test_staff_offer_the_help_of_a_member_with_the_town(staff_save):
    member = ClubUserFactory()

    assert staff_save(member, aid_available="on", aid_location_city="Lecco") == {}
    assert (member.aid_available, member.aid_location_city) == (True, "Lecco")


def test_an_old_helper_without_a_town_can_get_other_changes(staff_save):
    member = ClubUserFactory(aid_available=True, first_name="Ada")

    assert staff_save(member, first_name="Bea") == {}
    assert member.first_name == "Bea"


def test_what_the_member_has_written_in_the_meantime_counts(staff_save):
    member = ClubUserFactory()

    assert staff_save(member, meanwhile={"aid_location_city": "Como"}, aid_available="on") == {}
    assert (member.aid_available, member.aid_location_city) == (True, "Como")
