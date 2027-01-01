"""The numbers and the comments about a partner event are for the members and the staff."""

from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory, ExternalEventFactory
from apps.federation.models import (
    ExternalEventComment,
    ExternalEventInterest,
    FederationInfoPage,
)
from apps.notifications.models import NotificationQueue

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

NUMBERS = "interest-section__counts"
WHO_READS = "Only the active members and the staff of our club can read the comments."


def expired(**fields):
    return ClubUserFactory(membership_expiry=timezone.localdate() - timedelta(days=1), **fields)


@pytest.fixture
def event(active_member):
    event = ExternalEventFactory()
    ExternalEventInterest.objects.create(
        user=active_member, external_event=event, interest_level="going"
    )
    ExternalEventComment.objects.create(
        user=active_member, external_event=event, content="I bring the tent"
    )
    return event


@pytest.fixture
def address(event):
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-w"))
    return page.url + page.reverse_subpage(
        "event_detail", args=[event.source_club.code_in_address, event.pk]
    )


@pytest.fixture
def open_as(client, address):
    def open_page(user):
        client.force_login(user)
        response = client.get(address)
        assert response.status_code == 200
        return response

    return open_page


@pytest.mark.parametrize("who", ["member", "staff"])
def test_the_members_and_the_staff_see_them(open_as, active_member, who):
    user = active_member if who == "member" else ClubUserFactory(is_staff=True)

    page = open_as(user).text

    assert NUMBERS in page
    assert "I bring the tent" in page
    assert WHO_READS in page


@pytest.mark.parametrize("who", [ClubUserFactory, expired])
def test_an_account_without_a_membership_sees_neither(open_as, active_member, who):
    response = open_as(who())

    assert NUMBERS not in response.text
    assert "I bring the tent" not in response.text
    assert active_member.get_visible_name() not in response.text
    assert "No comments yet" not in response.text
    assert WHO_READS in response.text
    # Not only hidden: the page does not have them.
    assert response.context["interest_counts"] is None
    assert not response.context["comments"]


def test_who_wrote_a_comment_can_still_delete_it(client, open_as, address, event):
    former = expired()
    own = ExternalEventComment.objects.create(user=former, external_event=event, content="Mine")

    page = open_as(former).text
    assert "Mine" in page and "I bring the tent" not in page

    client.post(address + "comment/delete/", {"comment_id": own.pk})
    own.refresh_from_db()
    assert own.is_deleted


def test_a_new_comment_is_told_only_to_who_can_read_it(
    client, address, event, active_member, django_capture_on_commit_callbacks
):
    for user in (expired(), ClubUserFactory(is_staff=True)):
        ExternalEventComment.objects.create(user=user, external_event=event, content="Hello")
    client.force_login(active_member)

    with django_capture_on_commit_callbacks(execute=True):
        client.post(address + "comment/", {"content": "See you there"})

    told = NotificationQueue.objects.filter(notification_type="partner_event_comment")
    assert {notice.recipient.is_staff for notice in told} == {True}
