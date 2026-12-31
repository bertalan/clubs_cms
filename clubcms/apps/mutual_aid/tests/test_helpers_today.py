"""Only who may help today is a helper: on the map, on the page of one helper and in the JSON."""

from datetime import date

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.mutual_aid.areas import helpers_today, reachable_helpers
from apps.mutual_aid.models import AidRequest, MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

NOT_TODAY = [
    {"membership_expiry": None},
    {"membership_expiry": date(2020, 1, 1)},
    {"card_status": "suspended"},
    {"card_status": "terminated"},
    {"is_active": False},
]


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="helpers-today")
    )


@pytest.fixture
def member(client):
    viewer = ClubUserFactory(membership_expiry=timezone.localdate())
    client.force_login(viewer)
    return viewer


def url_of(page, name, helper=None):
    return page.url + page.reverse_subpage(name, kwargs={"pk": helper.pk} if helper else None)


def statuses(client, page, helper):
    listed = client.get(page.url)
    api = client.get(url_of(page, "helpers_api")).json()
    return {
        "listed": helper.display_name in listed.text,
        "count": listed.context["total_count"],
        "json": [row["id"] for row in api["helpers"]],
        "json_count": api["total"],
        "page": client.get(url_of(page, "helper_detail", helper)).status_code,
        "form": client.get(url_of(page, "contact_form", helper)).status_code,
    }


@pytest.mark.parametrize("fields", NOT_TODAY)
def test_who_cannot_help_today_is_nowhere(client, aid_page, member, fields):
    [helper] = add_helpers(1, display_name="AdaRider", **fields)

    assert statuses(client, aid_page, helper) == {
        "listed": False, "count": 0, "json": [], "json_count": 0, "page": 404, "form": 404,
    }  # fmt: skip


@pytest.mark.parametrize("fields", [
    {},
    {"membership_expiry": None, "is_staff": True},
    # Did not accept strangers: the members see them.
    {"aid_open_since": None},
])  # fmt: skip
def test_who_can_help_today_is_everywhere(client, aid_page, member, fields):
    [helper] = add_helpers(1, display_name="AdaRider", **fields)

    assert statuses(client, aid_page, helper) == {
        "listed": True, "count": 1, "json": [helper.pk], "json_count": 1, "page": 200, "form": 200,
    }  # fmt: skip


def test_nobody_can_write_to_a_former_member(client, aid_page, member):
    [helper] = add_helpers(1, membership_expiry=date(2020, 1, 1))

    client.post(url_of(aid_page, "contact_form", helper), {
        "requester_name": "Luca", "requester_phone": "+39 333 000009",
        "issue_type": "flat_tire", "urgency": "high", "location": "SS 42",
        "description": "The rear tire has a hole.",
    })  # fmt: skip

    assert not AidRequest.objects.exists()


@pytest.mark.parametrize("fields", NOT_TODAY)
def test_the_open_form_and_the_members_follow_the_same_rule(fields):
    add_helpers(3, **fields)

    assert not helpers_today().exists()
    assert not reachable_helpers().exists()
