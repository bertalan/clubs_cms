"""A yearly plan ends on the same day every year, also across a leap year."""

from datetime import UTC, date, datetime

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.factories import ProductFactory
from apps.members.models import MembershipRequest
from apps.members.tests.test_ask_again import member_with
from apps.members.utils import new_expiry


@pytest.fixture
def at(monkeypatch):
    """Move the clock to noon of a day."""

    def move(day):
        noon = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        monkeypatch.setattr("django.utils.timezone.now", lambda: noon)

    return move


@pytest.mark.parametrize(
    "days, start, end",
    [
        (365, date(2027, 12, 31), date(2028, 12, 31)),
        (365, date(2028, 12, 31), date(2029, 12, 31)),
        (365, date(2028, 2, 29), date(2029, 2, 28)),
        (365, date(2029, 2, 28), date(2030, 2, 28)),
        (365, date(2027, 3, 1), date(2028, 3, 1)),
        (730, date(2027, 12, 31), date(2029, 12, 31)),
        (4 * 365, date(2028, 2, 29), date(2032, 2, 29)),
        # Not whole years: days, as written in the plan
        (30, date(2028, 2, 10), date(2028, 3, 11)),
        (366, date(2027, 12, 31), date(2028, 12, 31)),
        (366, date(2028, 12, 31), date(2030, 1, 1)),
        (1, date(2027, 12, 31), date(2028, 1, 1)),
        (0, date(2027, 12, 31), date(2027, 12, 31)),
    ],
)
def test_the_day_the_membership_ends(at, days, start, end):
    at(date(2027, 1, 1))
    assert new_expiry(days, start) == end


def test_a_late_renewal_counts_from_today(at):
    at(date(2028, 2, 29))

    assert new_expiry(365, date(2028, 2, 28)) == date(2029, 2, 28)
    assert new_expiry(365) == date(2029, 2, 28)
    assert new_expiry(30, date(2028, 2, 28)) == date(2028, 3, 30)


@pytest.mark.django_db
@pytest.mark.parametrize("way", ["request", "card panel"])
def test_an_early_renewal_keeps_the_day(at, client, admin_user, way):
    plan = ProductFactory(validity_days=365)
    member = member_with(plan, membership_expiry=date(2027, 12, 31))

    for year in (2027, 2028):
        at(date(year, 12, 15))
        client.force_login(admin_user)  # the last session is over
        if way == "request":
            assert member.ask_for(plan) == "renewal"
            assert MembershipRequest.objects.get(status="pending").approve()
        else:
            client.post(
                reverse("members_renew_card", args=[member.pk]), {"shown": member.card_as_shown}
            )
        member.refresh_from_db()
        assert member.membership_expiry == date(year + 1, 12, 31)


@pytest.mark.django_db
def test_two_plans_approved_one_after_the_other(at):
    at(date(2027, 12, 15))
    year, month = ProductFactory(validity_days=365), ProductFactory(validity_days=30)
    member = member_with(year, membership_expiry=date(2027, 12, 31))

    for plan, end in ((year, date(2028, 12, 31)), (month, date(2029, 1, 30))):
        assert MembershipRequest.objects.create(user=member, product=plan).approve()
        member.refresh_from_db()
        assert member.membership_expiry == end


@pytest.mark.django_db
@pytest.mark.parametrize("card", [{}, {"card_status": "terminated"}])
def test_a_new_card_ends_on_the_same_day_of_next_year(at, card):
    at(date(2027, 12, 31))
    plan = ProductFactory(validity_days=365)
    member = member_with(plan, membership_expiry=date(2027, 6, 1), **card)

    if card:
        assert MembershipRequest.objects.create(user=member, product=plan).approve()
    else:
        assert member.issue_card()

    member.refresh_from_db()
    assert member.membership_expiry == date(2028, 12, 31)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "days, text", [(365, "1 year"), (730, "2 years"), (366, "366 days"), (30, "30 days")]
)
def test_staff_read_the_same_length_as_the_member(admin_client, days, text):
    plan = ProductFactory(validity_days=days, price="40.00")
    member = member_with(plan)
    asked = MembershipRequest.objects.create(user=member, product=plan)

    for address, line in (
        (reverse("clubusers:edit", args=[member.pk]), f"€40.00 · {text}"),
        (reverse("membership_requests:edit", args=[asked.pk]), f"Validity: {text}"),
    ):
        soup = BeautifulSoup(admin_client.get(address).content, "html.parser")
        assert line in soup.get_text(" ", strip=True)
