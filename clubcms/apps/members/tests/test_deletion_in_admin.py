"""Whoever deletes an account in the admin, from any page, deletes what a request deletes."""

import pytest
from allauth.account.models import EmailAddress
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from wagtail.log_actions import log
from wagtail.models import ModelLogEntry

from apps.core.models import Comment
from apps.events.models import EventRegistration
from apps.factories import AidRequestFactory, ClubUserFactory, EventRegistrationFactory
from apps.members import deletion
from apps.members.models import ClubUser
from apps.members.tests import test_deletion_request as on_request
from apps.members.tests.test_deletion_request import (
    count_rows,
    event_in,
    is_there,
    rows_with_the_address,
)
from apps.mutual_aid.models import AidRequest

pytestmark = pytest.mark.django_db

# The same people and the same browser of the staff.
english, ada, boss, panel = on_request.english, on_request.ada, on_request.boss, on_request.panel

WAYS = ["members", "users", "bulk"]


def delete(browser, way, *members):
    if way == "bulk":
        page = reverse("wagtail_bulk_action", args=["members", "clubuser", "delete"])
        page += "?" + "&".join(f"id={member.pk}" for member in members)
        page += "&next=" + reverse("wagtailusers_users:index")
    else:
        [member] = members
        pages = {"members": "clubusers:delete", "users": "wagtailusers_users:delete"}
        page = reverse(pages[way], args=[member.pk])
    return browser.post(page, follow=True)


@pytest.mark.parametrize("way", WAYS)
def test_every_page_deletes_what_a_request_deletes(ada, boss, panel, way, mailoutbox):
    rows_with_the_address("ADA@example.org")
    rows_with_the_address("other@example.org")
    sent = AidRequestFactory(requester_user=ada)
    paid = EventRegistrationFactory(
        event=event_in(-20), user=ada, payment_amount=20, payment_status="paid", notes="No garlic"
    )
    driver = EventRegistrationFactory(
        event=event_in(5),
        user=ClubUserFactory(),
        has_passenger=True,
        passenger_member=ada,
        passenger_first_name="Ada",
    )
    comment = Comment.objects.create(user=ada, content="Hello", content_object=paid.event)
    for row in (ada, comment):
        log(instance=row, action="wagtail.edit", user=boss)

    answer = delete(panel, way, ada)

    assert "1 account was deleted." in answer.text
    assert not is_there(ada)
    paid.refresh_from_db()
    driver.refresh_from_db()
    assert (paid.user, paid.notes, paid.payment_amount) == (None, "", 20)
    assert (driver.passenger_member, driver.passenger_first_name) == (None, "")
    assert not AidRequest.objects.filter(pk=sent.pk).exists()
    # Of each kind the row of the other address, and the two registrations above.
    assert count_rows() == [1, 1, 1, 3]
    assert not ModelLogEntry.objects.filter(label__contains="Ada").exists()
    assert mailoutbox == []


@pytest.mark.parametrize("way", WAYS)
def test_every_page_gives_the_place_to_the_waiting_list(ada, panel, way):
    event = event_in(5, max_attendees=1)
    EventRegistrationFactory(
        event=event, user=ada, status="registered", payment_amount=20, payment_status="pending"
    )
    waiting = EventRegistrationFactory(event=event, user=ClubUserFactory(), status="waitlist")

    delete(panel, way, ada)

    waiting.refresh_from_db()
    assert waiting.holds_seats
    assert EventRegistration.objects.get(user=None).status == "cancelled"


@pytest.mark.parametrize("way", WAYS)
def test_money_for_an_event_to_come_stops_every_page(ada, panel, way):
    EventRegistrationFactory(
        event=event_in(5), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )

    answer = delete(panel, way, ada)

    assert "First decide about the refund" in answer.text
    assert "deleted." not in answer.text
    assert is_there(ada)


def test_one_who_cannot_go_does_not_keep_the_others(ada, boss, panel):
    EventRegistrationFactory(
        event=event_in(5), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )
    others = [ClubUserFactory(), ClubUserFactory()]

    answer = delete(panel, "bulk", ada, *others)

    assert "2 accounts were deleted." in answer.text
    assert f"{ada.get_visible_name(viewer=boss)}: The member has paid" in answer.text
    assert [is_there(member) for member in (ada, *others)] == [True, False, False]


@pytest.mark.parametrize("way", WAYS)
def test_who_had_asked_still_gets_the_last_email(ada, panel, way, mailoutbox):
    deletion.ask(ada)

    delete(panel, way, ada)

    [message] = mailoutbox
    assert message.to == ["ada@example.org"]
    assert not is_there(ada)


@pytest.mark.parametrize("way", WAYS)
def test_to_open_the_page_deletes_nothing(ada, panel, way):
    pages = {
        "members": reverse("clubusers:delete", args=[ada.pk]),
        "users": reverse("wagtailusers_users:delete", args=[ada.pk]),
        "bulk": reverse("wagtail_bulk_action", args=["members", "clubuser", "delete"]) + f"?id={ada.pk}",
    }

    assert panel.get(pages[way]).status_code == 200
    assert is_there(ada)


@pytest.mark.parametrize("way", WAYS)
def test_staff_delete_neither_the_owner_of_the_site_nor_themselves(boss, settings, way):
    settings.STAFF_TWO_STEP = "optional"
    helper = ClubUserFactory(is_staff=True)
    helper.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "delete_clubuser"])
    )
    browser = Client()
    browser.force_login(helper)

    delete(browser, way, boss)
    delete(browser, way, helper)

    assert is_there(boss) and is_there(helper)


def test_the_other_admin_has_no_page_of_the_accounts():
    """It would delete them without any of this."""
    assert not admin.site.is_registered(ClubUser)


def test_the_addresses_of_the_account_count(ada, panel):
    EmailAddress.objects.create(user=ada, email="old@example.org", verified=True)
    rows_with_the_address("old@example.org")

    delete(panel, "members", ada)

    assert count_rows() == [0, 0, 0, 0]
