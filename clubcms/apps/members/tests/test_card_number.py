"""One generator gives every card number, and never the same one twice."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone
from wagtail.models import Site

from apps.factories import ClubUserFactory, ProductFactory
from apps.members import utils
from apps.members.models import CardNumberSequence, MembershipRequest
from apps.members.utils import generate_card_number
from apps.website.models import SiteSettings

YEAR = timezone.localdate().year


def set_prefix(prefix):
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.card_number_prefix = prefix
    settings.full_clean()
    settings.save()


def approve(user):
    request = MembershipRequest.objects.create(user=user, product=ProductFactory())
    assert request.approve()


def issue(user):
    assert user.issue_card()


def set_date(user):
    user.membership_date = date(YEAR, 1, 15)
    user.save()


@pytest.mark.django_db
@pytest.mark.parametrize("give_card", [approve, issue, set_date])
def test_every_way_to_get_a_card_uses_the_same_sequence(give_card):
    ClubUserFactory(card_number=f"AQR-{YEAR}-7341")
    first, second = ClubUserFactory(), ClubUserFactory()

    give_card(first)
    give_card(second)

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.card_number == f"AQR-{YEAR}-7342"
    assert second.card_number == f"AQR-{YEAR}-7343"


@pytest.mark.django_db
def test_first_number_of_a_year():
    assert generate_card_number(2031) == "AQR-2031-0001"
    assert generate_card_number(2031) == "AQR-2031-0002"
    assert generate_card_number(2032) == "AQR-2032-0001"


@pytest.mark.django_db
def test_date_set_by_hand_gives_the_year_of_that_date():
    assert ClubUserFactory(membership_date=date(2019, 5, 1)).card_number == "AQR-2019-0001"


@pytest.mark.django_db
def test_a_number_is_not_given_again_after_the_member_is_deleted():
    member = ClubUserFactory()
    member.issue_card()
    number = member.card_number
    member.delete()

    assert generate_card_number() != number


@pytest.mark.django_db
def test_new_card_changes_the_number_only_when_asked():
    member = ClubUserFactory(card_number="2024-0007", membership_date=date(2024, 1, 1))

    member.issue_card()
    member.save()
    assert member.card_number == "2024-0007"

    member.issue_card(force_new=True)
    assert member.card_number == f"AQR-{YEAR}-0001"


@pytest.mark.django_db
@pytest.mark.parametrize("number", ["AQR-{y}-abc", "AQR-{y}-", "AQR-{y}-1-2", "AQR-{y}-12345678901"])
def test_numbers_typed_by_hand_do_not_break_the_sequence(number):
    ClubUserFactory(card_number=number.format(y=YEAR))

    assert generate_card_number() == f"AQR-{YEAR}-0001"


@pytest.mark.django_db
def test_prefix_comes_from_the_site_settings():
    member = ClubUserFactory()
    member.issue_card()
    set_prefix("MCR")

    assert generate_card_number() == f"MCR-{YEAR}-0001"
    member.refresh_from_db()
    assert member.card_number == f"AQR-{YEAR}-0001"

    set_prefix("")
    assert generate_card_number() == f"{YEAR}-0001"


@pytest.mark.django_db
@pytest.mark.parametrize("prefix", ["M C", "M-C", "È", "<b>"])
def test_prefix_takes_only_letters_and_digits(prefix):
    with pytest.raises(ValidationError):
        set_prefix(prefix)


@pytest.mark.django_db
def test_works_without_a_default_site():
    Site.objects.all().delete()

    assert generate_card_number() == f"AQR-{YEAR}-0001"


def test_parallel_requests_get_different_numbers(
    django_db_setup, django_db_blocker, monkeypatch
):
    """Real connections and commits: no test transaction, so clean up by hand."""
    monkeypatch.setattr(utils, "card_number_prefix", lambda: "PARALLEL")

    def work(_):
        try:
            return [generate_card_number(2099) for _ in range(5)]
        finally:
            connection.close()

    with django_db_blocker.unblock():
        try:
            with ThreadPoolExecutor(8) as pool:
                numbers = [n for part in pool.map(work, range(8)) for n in part]
        finally:
            CardNumberSequence.objects.filter(prefix="PARALLEL").delete()
            connection.close()

    assert sorted(numbers) == [f"PARALLEL-2099-{n:04d}" for n in range(1, 41)]
