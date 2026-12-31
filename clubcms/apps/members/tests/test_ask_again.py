"""Who left the club can ask for the same plan again, and an approval brings them back."""

from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Locale, Page

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembersAreaPage, MembershipRequest
from apps.website.models import MembershipPlansPage

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()


def in_days(days):
    return TODAY + timedelta(days=days)


LEFT = [
    {"membership_expiry": in_days(-1)},
    {"membership_expiry": in_days(-1), "card_status": "suspended"},
    {"membership_expiry": in_days(100), "card_status": "terminated"},
    {"membership_expiry": None, "card_status": "terminated"},
]
STILL_HAS_IT = [
    {"membership_expiry": in_days(100)},
    # Who renews early writes to the club: the site takes the request from the day after.
    {"membership_expiry": in_days(0)},
    {"membership_expiry": in_days(100), "card_status": "suspended"},
    # Added by staff, without an end.
    {"membership_expiry": None},
]


@pytest.fixture
def plan():
    return ProductFactory(locale=Locale.get_default(), validity_days=365)


@pytest.fixture
def area():
    return Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )


@pytest.fixture
def plans_page():
    return Page.objects.get(depth=2).add_child(
        instance=MembershipPlansPage(title="Plans", slug="plans")
    )


def member_with(plan, **fields):
    member = ClubUserFactory(card_number="CLUB-1", **fields)
    member.products.add(plan)
    return member


def ask(client, area, plan):
    client.post(f"{area.url}membership-request/{plan.pk}/")
    return MembershipRequest.objects.filter(product=plan, status="pending").exists()


def pages_with_the_button(client, area, plans_page, plan):
    address = f"membership-request/{plan.pk}/"
    return [address in client.get(url).text for url in (f"{area.url}card/", plans_page.url)]


@pytest.mark.parametrize("fields", LEFT)
def test_who_left_can_ask_for_the_same_plan(client, area, plans_page, plan, fields):
    client.force_login(member_with(plan, **fields))

    assert pages_with_the_button(client, area, plans_page, plan) == [True, True]
    assert "Your Membership Products" not in client.get(f"{area.url}card/").text
    assert ask(client, area, plan)


@pytest.mark.parametrize("fields", STILL_HAS_IT)
def test_who_still_has_a_plan_does_not_ask_for_it(client, area, plans_page, plan, fields):
    client.force_login(member_with(plan, **fields))

    assert pages_with_the_button(client, area, plans_page, plan) == [False, False]
    assert "Your Membership Products" in client.get(f"{area.url}card/").text
    assert not ask(client, area, plan)


@pytest.mark.parametrize("fields", STILL_HAS_IT)
def test_another_plan_is_always_free(client, area, plans_page, plan, fields):
    client.force_login(member_with(ProductFactory(), **fields))

    assert pages_with_the_button(client, area, plans_page, plan) == [True, True]
    assert ask(client, area, plan)


# ---------------------------------------------------------------------------
# The approval
# ---------------------------------------------------------------------------


def approved(plan, **fields):
    member = member_with(plan, membership_date=in_days(-700), **fields)
    assert MembershipRequest.objects.create(user=member, product=plan).approve()
    member.refresh_from_db()
    return member


@pytest.mark.parametrize("expiry", [in_days(100), in_days(-100), None])
def test_after_a_closed_card_the_approval_gives_a_new_one(expiry):
    plan = ProductFactory(validity_days=30)

    member = approved(
        plan, membership_expiry=expiry, card_status="terminated", card_status_reason="Left"
    )

    assert member.is_active_member
    assert member.membership_expiry == in_days(30)
    assert member.membership_date == TODAY
    assert member.card_number not in ("", "CLUB-1")
    assert (member.card_status, member.card_status_reason) == ("active", "")
    assert list(member.held_products) == [plan]


@pytest.mark.parametrize("expiry, days", [(in_days(100), 130), (in_days(-100), 30), (None, 30)])
def test_a_suspended_card_stays_suspended(expiry, days):
    member = approved(
        ProductFactory(validity_days=30),
        membership_expiry=expiry, card_status="suspended", card_status_reason="Fee",
    )  # fmt: skip

    assert (member.card_status, member.card_status_reason) == ("suspended", "Fee")
    assert (member.card_number, member.membership_expiry) == ("CLUB-1", in_days(days))
    assert member.membership_date == in_days(-700)


@pytest.mark.parametrize("expiry, days", [(in_days(100), 130), (in_days(-100), 30)])
def test_a_card_in_order_keeps_its_number_and_its_days(expiry, days):
    member = approved(ProductFactory(validity_days=30), membership_expiry=expiry)

    assert (member.card_number, member.membership_expiry) == ("CLUB-1", in_days(days))
    assert member.membership_date == in_days(-700)
