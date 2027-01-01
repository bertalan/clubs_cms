"""A stranger reaches only the helpers who said yes: the others help the members."""

import re
from datetime import timedelta
from importlib import import_module

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.forms import modelform_factory
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page, Site

from apps.factories import ClubUserFactory
from apps.members.admin import clubuser_viewset
from apps.members.forms import AidAvailabilityForm
from apps.members.models import ClubUser, MembersAreaPage
from apps.mutual_aid.areas import MIN_MEMBERS, public_areas
from apps.mutual_aid.models import AidRequest, MutualAidPage
from apps.mutual_aid.services import send_to_helpers
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_ask_for_help import request_data, worker_emails
from apps.notifications.models import NotificationQueue

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="open-requests")
    )


@pytest.fixture
def ask_url(aid_page):
    return aid_page.url + aid_page.reverse_subpage("ask_for_help")


@pytest.fixture
def answer_url(aid_page):
    return aid_page.url + aid_page.reverse_subpage("open_requests")


@pytest.fixture
def availability_url():
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    return area.url + "aid/"


def only_for_members(number, **fields):
    return add_helpers(number, aid_open_since=None, **fields)


def has_said_yes(member):
    member.refresh_from_db()
    return member.aid_open_since is not None


# ---------------------------------------------------------------------------
# No path of a stranger ends at a helper who did not say yes
# ---------------------------------------------------------------------------


def test_nobody_has_said_yes_by_default():
    assert ClubUserFactory(aid_available=True).aid_open_since is None


def test_the_form_reaches_only_who_said_yes(client, ask_url):
    only_for_members(4)
    [willing] = add_helpers(1)

    client.post(ask_url, request_data())

    assert [message.to for message in worker_emails()] == [[willing.email]]


def test_without_a_yes_the_form_is_closed(client, ask_url):
    only_for_members(4)

    assert client.get(ask_url).context["form"] is None
    for area in ("-", "Bergamo"):
        assert client.post(ask_url, request_data(area=area)).status_code == 200
    assert not AidRequest.objects.exists()
    assert not worker_emails()


def test_a_yes_taken_back_counts_before_the_worker_starts(client, ask_url):
    [first, second] = add_helpers(2)
    client.post(ask_url, request_data())
    ClubUser.objects.filter(pk=first.pk).update(aid_open_since=None)

    assert [message.to for message in worker_emails()] == [[second.email]]


def test_a_job_done_again_reaches_nobody_who_said_no(client, ask_url):
    [helper] = add_helpers(1)
    client.post(ask_url, request_data())
    ClubUser.objects.filter(pk=helper.pk).update(aid_open_since=None)
    request = AidRequest.objects.get()

    for _attempt in range(2):
        send_to_helpers(request.pk, ask_url)
        AidRequest.objects.update(emails="pending")

    assert not mail.outbox


def test_the_numbers_count_only_who_said_yes():
    add_helpers(2)
    only_for_members(5)

    # Seven members wrote the name of the town, but only two of them said yes.
    assert public_areas() == [{"area": "", "members": None}]


def test_a_list_made_before_the_update_is_not_used():
    """It counted everybody, and it stays in the cache until midnight."""
    only_for_members(3)
    cache.set(
        f"mutual_aid_today_{timezone.localdate()}",
        {"areas": [{"area": "Bergamo", "members": 3}], "names": {}},
    )

    assert public_areas() == []


def test_a_member_still_reaches_a_helper_who_said_no(client, aid_page):
    [helper] = only_for_members(1)
    client.force_login(add_helpers(1)[0])
    page = aid_page.url + aid_page.reverse_subpage("contact_form", kwargs={"pk": helper.pk})

    client.post(page, request_data())

    assert AidRequest.objects.get().helper == helper
    assert NotificationQueue.objects.filter(recipient=helper).exists()


def test_the_update_says_yes_for_nobody():
    """And the way back works too."""
    update = "0020_open_requests_and_calendar"
    before = import_module(f"apps.members.migrations.{update}").Migration.dependencies
    [helper] = add_helpers(1)

    for target in (before, [("members", update)]):
        # The queued foreign key checks would block the ALTER TABLE.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        MigrationExecutor(connection).migrate(target)

    updated = ClubUser.objects.values("aid_available", "aid_open_since").get(pk=helper.pk)
    assert updated == {"aid_available": True, "aid_open_since": None}


# ---------------------------------------------------------------------------
# The answer belongs to the member
# ---------------------------------------------------------------------------


def form_data(**changes):
    return {"aid_available": "on", "aid_radius_km": 25, "aid_location_city": "Bergamo"} | changes


def test_a_member_says_yes_and_takes_it_back(client, availability_url):
    [helper] = only_for_members(1)
    client.force_login(helper)

    client.post(availability_url, form_data())
    assert not has_said_yes(helper)

    client.post(availability_url, form_data(aid_from_everybody="on"))
    assert has_said_yes(helper)
    assert helper.aid_open_since == timezone.localdate()
    assert client.get(availability_url).context["form"]["aid_from_everybody"].value() is True

    client.post(availability_url, form_data())
    assert not has_said_yes(helper)


def test_the_day_of_the_yes_stays_when_the_member_changes_something_else():
    [helper] = add_helpers(1)
    helper.aid_open_since = first = timezone.localdate() - timedelta(days=40)

    form = AidAvailabilityForm(form_data(aid_from_everybody="on", aid_notes="Van"), instance=helper)
    assert form.is_valid()
    form.save()

    helper.refresh_from_db()
    assert (helper.aid_open_since, helper.aid_notes) == (first, "Van")


def test_the_box_says_what_happens(client, availability_url):
    client.force_login(only_for_members(1)[0])

    html = client.get(availability_url).content.decode()

    [box] = re.findall(r'<input[^>]*name="aid_from_everybody"[^>]*>', html)
    assert "checked" not in box
    help_id = re.search(r'aria-describedby="([^"]+)"', box)[1]
    text = re.search(rf'<div[^>]*id="{help_id}"[^>]*>(.*?)</div>', html, re.S)[1]
    assert "without seeing your contacts" in text
    assert "only members can ask you for help" in text


def test_nobody_else_can_say_yes(admin_client):
    [helper] = only_for_members(1)
    edit = reverse(clubuser_viewset.get_url_name("edit"), args=[helper.pk])

    html = admin_client.get(edit).content.decode()

    assert "Not accepted" in html
    assert 'name="aid_open_since"' not in html
    assert "aid_open_since" not in modelform_factory(ClubUser, fields="__all__").base_fields


def test_the_yes_goes_away_with_the_other_details():
    [helper] = add_helpers(1)

    helper.clear_aid_data()

    assert not has_said_yes(helper)
    assert not helper.has_aid_data


def test_a_yes_alone_is_shown_and_deleted_while_the_function_is_off(client, availability_url, switch):
    switch(mutual_aid_enabled=False)
    member = ClubUserFactory(aid_open_since=timezone.localdate())
    client.force_login(member)

    assert "Requests from people who are not members" in client.get(availability_url).text
    client.post(availability_url)

    assert not has_said_yes(member)


# ---------------------------------------------------------------------------
# The question on the help page
# ---------------------------------------------------------------------------


def test_the_help_page_asks_who_offers_help(client, aid_page, answer_url):
    [helper] = only_for_members(1)
    client.force_login(helper)

    html = client.get(aid_page.url).text
    assert "Do you also accept requests from people who are not members?" in html
    assert "without seeing your contacts" in html

    page = client.post(answer_url, {"answer": "yes"}, follow=True)
    assert has_said_yes(helper)
    assert "You also accept requests from people who are not members." in page.text

    client.post(answer_url, {"answer": "no"})
    assert not has_said_yes(helper)


def test_the_help_page_does_not_ask_who_offers_nothing(client, aid_page, answer_url):
    member = ClubUserFactory(membership_expiry=timezone.localdate())
    client.force_login(member)

    assert answer_url not in client.get(aid_page.url).text
    client.post(answer_url, {"answer": "yes"})
    assert not has_said_yes(member)


@pytest.mark.parametrize("data", [{}, {"answer": ""}, {"answer": "maybe"}])
def test_only_a_clear_yes_is_a_yes(client, answer_url, data):
    [helper] = only_for_members(1)
    client.force_login(helper)

    client.get(answer_url, {"answer": "yes"})
    client.post(answer_url, data)

    assert not has_said_yes(helper)


def test_a_visitor_answers_for_nobody(client, answer_url):
    [helper] = only_for_members(1)

    assert client.post(answer_url, {"answer": "yes"}).status_code == 302
    assert not has_said_yes(helper)


# ---------------------------------------------------------------------------
# What a yes says and opens
# ---------------------------------------------------------------------------

COUNTS = (
    "You also count, without your name, among the members who can help in your area. "
    "Visitors and partner clubs can read the name of a town if at least 3 of you wrote it, "
    "and how many you are if you are at least 3."
)


def test_who_says_yes_reads_first_that_they_count(client, aid_page, availability_url):
    """In both places where they can say it."""
    assert MIN_MEMBERS == 3
    client.force_login(only_for_members(1)[0])

    for url in (aid_page.url, availability_url):
        assert COUNTS in client.get(url).text


def test_the_switches_say_what_they_open(admin_client):
    site = Site.objects.get(is_default_site=True)
    url = reverse("wagtailsettings:edit", args=["website", "sitesettings", site.pk])

    text = " ".join(admin_client.get(url).text.split())

    assert "It also opens a public form without login" in text
    assert "how many members are interested in their events" in text
    assert text.count("if you allow it on the page of that club") == 2
