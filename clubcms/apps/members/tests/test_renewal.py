"""A member renews from 30 days before the expiry, and the days left are not lost."""

from datetime import UTC, date, datetime, timedelta
from threading import Barrier

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.factories import ProductFactory
from apps.members import retention
from apps.members.models import RENEWAL_DAYS, MembershipRequest
from apps.members.tests.test_ask_again import (
    area,
    ask,
    in_days,
    italian,
    italian_pages,
    italian_plan,
    member_with,
    plan,
    plans_page,
)
from apps.members.utils import new_expiry
from apps.notifications.models import NotificationQueue
from apps.notifications.tasks import check_expiring_memberships

__all__ = ["area", "italian", "italian_pages", "italian_plan", "plan", "plans_page"]  # fixtures

pytestmark = pytest.mark.django_db

TOO_EARLY = "You can renew this membership from"
WAITING = "You already have a pending request for this product."


def buttons(client, area, plans_page, plan):
    """The text of the button for this plan on the card and on the page of the plans."""
    found = []
    for url in (f"{area.url}card/", plans_page.url):
        soup = BeautifulSoup(client.get(url).content, "html.parser")
        link = soup.select_one(f"a[href$='membership-request/{plan.pk}/']")
        found.append(link and link.get_text(strip=True))
    return found


def texts(client, area, plans_page):
    return [
        " ".join(client.get(url).text.split()) for url in (f"{area.url}card/", plans_page.url)
    ]


@pytest.fixture
def at(monkeypatch):
    """Move the clock."""

    def move(moment):
        monkeypatch.setattr("django.utils.timezone.now", lambda: moment)

    return move


# ---------------------------------------------------------------------------
# From when
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "days, button",
    [
        (31, None),
        (30, "Renew this membership"),
        (1, "Renew this membership"),
        (0, "Renew this membership"),
        (-1, "Request this membership"),
    ],
)
def test_the_button_is_there_when_the_site_takes_the_request(
    client, area, plans_page, plan, days, button
):
    client.force_login(member_with(plan, membership_expiry=in_days(days)))

    assert buttons(client, area, plans_page, plan) == [button, button]
    assert ask(client, area, plan) is bool(button)


def test_who_asks_too_early_reads_the_day(client, area, plans_page, plan):
    client.force_login(member_with(plan, membership_expiry=in_days(31)))
    day = f"{TOO_EARLY} {date_format(in_days(1))}."

    assert all(day in text for text in texts(client, area, plans_page))
    answer = client.post(f"{area.url}membership-request/{plan.pk}/", follow=True)
    assert f"You already have this membership. {day}" in answer.text


def test_without_an_expiry_there_is_no_day_to_read(client, area, plans_page, plan):
    client.force_login(member_with(plan, membership_expiry=None))

    assert not any(TOO_EARLY in text for text in texts(client, area, plans_page))
    answer = client.post(f"{area.url}membership-request/{plan.pk}/", follow=True)
    assert "You already have this membership." in answer.text
    assert TOO_EARLY not in answer.text


def test_the_day_is_the_one_of_the_club(at, plan):
    member = member_with(plan, membership_expiry=date(2027, 2, 1))

    # In Rome it is still January 1, then already January 2.
    for hour, state in ((22, "held"), (23, "renewal")):
        at(datetime(2027, 1, 1, hour, 30, tzinfo=UTC))
        assert member.with_request_state([plan])[0].request_state == state


# ---------------------------------------------------------------------------
# One request at a time
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("days", [10, -10])
def test_while_a_request_waits_there_is_no_button(client, area, plans_page, plan, days):
    client.force_login(member_with(plan, membership_expiry=in_days(days)))
    assert ask(client, area, plan)

    assert buttons(client, area, plans_page, plan) == [None, None]
    assert all(WAITING in text for text in texts(client, area, plans_page))
    ask(client, area, plan)
    assert MembershipRequest.objects.count() == 1

    MembershipRequest.objects.get().reject()
    assert all(buttons(client, area, plans_page, plan))


def test_a_renewal_is_one_in_all_the_languages(client, area, italian_pages, plan, italian_plan):
    client.force_login(member_with(plan, membership_expiry=in_days(10)))

    assert ask(client, italian_pages[0], italian_plan)
    assert not ask(client, area, plan)


def test_two_clicks_send_one_request(in_threads):
    def make():
        plan = ProductFactory()
        return member_with(plan, membership_expiry=in_days(10)), plan

    [(member, plan)] = in_threads(make)
    together = Barrier(2, timeout=10)

    def click():
        together.wait()
        return member.ask_for(plan)

    try:
        assert sorted(in_threads(click, click)) == ["pending", "renewal"]
        assert MembershipRequest.objects.count() == 1
    finally:
        in_threads(member.delete, plan.delete)


# ---------------------------------------------------------------------------
# The new expiry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("way", ["request", "card panel"])
@pytest.mark.parametrize(
    "expiry, start", [(30, 30), (1, 1), (0, 0), (-1, 0), (-40, 0)]
)
def test_the_new_period_starts_from_the_old_expiry(admin_client, plan, way, expiry, start):
    member = member_with(plan, membership_expiry=in_days(expiry))
    if way == "request":
        request = MembershipRequest.objects.create(user=member, product=plan)
        address = reverse("members_approve_request", args=[request.pk])
    else:
        address = reverse("members_renew_card", args=[member.pk])

    admin_client.post(address, {"shown": member.card_as_shown})

    member.refresh_from_db()
    assert member.membership_expiry == new_expiry(365, in_days(start))


def test_a_late_approval_counts_from_its_own_day(at, plan):
    member = member_with(plan, membership_expiry=in_days(5))
    assert member.ask_for(plan) == "renewal"

    day = in_days(10)
    at(timezone.now() + timedelta(days=10))
    assert MembershipRequest.objects.get().approve()

    member.refresh_from_db()
    assert member.membership_expiry == new_expiry(365, day)


def test_a_membership_that_ends_on_a_leap_day(at, plan):
    member = member_with(plan, membership_expiry=date(2028, 2, 29))
    at(datetime(2028, 1, 30, 12, tzinfo=UTC))
    assert member.ask_for(plan) == "renewal"

    assert MembershipRequest.objects.get().approve()

    member.refresh_from_db()
    assert member.membership_expiry == date(2029, 2, 28)


def test_the_expiry_is_one_for_all_the_plans_of_a_member(plan):
    """Who renews one plan has the others too until the new day, and cannot renew them again."""
    other = ProductFactory()
    member = member_with(plan, membership_expiry=in_days(10))
    member.products.add(other)
    assert member.ask_for(plan) == "renewal"

    assert MembershipRequest.objects.get().approve()

    member.refresh_from_db()
    assert member.membership_expiry == new_expiry(365, in_days(10))
    assert {p.request_state for p in member.with_request_state([plan, other])} == {"held"}


@pytest.mark.parametrize("days, is_warned", [(100, True), (10, False)])
def test_staff_read_a_warning_only_if_the_member_does_not_renew(
    admin_client, plan, days, is_warned
):
    member = member_with(plan, membership_expiry=in_days(days))
    request = MembershipRequest.objects.create(user=member, product=plan)

    page = admin_client.get(reverse("membership_requests:edit", args=[request.pk])).text

    assert ("This member already has this product assigned." in page) is is_warned


# ---------------------------------------------------------------------------
# The reminders and the deletion of the data
# ---------------------------------------------------------------------------


def reminder_of(member):
    check_expiring_memberships()
    return NotificationQueue.objects.filter(recipient=member, channel="email").first()


@pytest.mark.parametrize("days", [RENEWAL_DAYS, 7])
def test_the_reminder_leads_to_a_button_that_works(client, area, plans_page, plan, days):
    member = member_with(plan, membership_expiry=in_days(days))
    client.force_login(member)

    reminder = reminder_of(member)

    assert "Renew it" in reminder.body
    assert f"membership-request/{plan.pk}/" in client.get(reminder.url).text
    assert ask(client, area, plan)


def test_who_has_asked_is_not_told_to_renew(plan):
    member = member_with(plan, membership_expiry=in_days(7))
    member.ask_for(plan)

    body = reminder_of(member).body

    assert "Renew it" not in body
    assert date_format(in_days(7)) in body
    assert "has your request" in body


def test_a_closed_card_has_nothing_to_renew(plan):
    member = member_with(plan, membership_expiry=in_days(7), card_status="terminated")

    assert reminder_of(member) is None


@pytest.mark.parametrize(
    "status, days_later, planned",
    [(None, 400, 1), ("pending", 400, 0), ("approved", 400, 0), ("approved", 800, 1)],
)
def test_who_renews_early_has_not_left(at, plan, status, days_later, planned):
    member = member_with(plan, membership_expiry=in_days(10))
    if status:
        request = MembershipRequest.objects.create(user=member, product=plan)
        if status == "approved":
            assert request.approve()

    at(timezone.now() + timedelta(days=days_later))

    assert retention.delete_former_members() == {"planned": planned, "deleted": 0}
