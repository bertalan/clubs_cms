"""One generator gives every card number, and never the same one twice."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.forms import modelform_factory
from django.utils import timezone
from wagtail.models import Site

from apps.events.models import MoneyMovement
from apps.factories import ClubUserFactory, EventRegistrationFactory, ProductFactory
from apps.members import utils
from apps.members.models import CardNumberSequence, ClubUser, MembershipRequest
from apps.members.utils import generate_card_number
from apps.website.models import SiteSettings


def year():
    return timezone.localdate().year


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
    user.membership_date = date(year(), 1, 15)
    user.save()


@pytest.mark.django_db
@pytest.mark.parametrize("give_card", [approve, issue, set_date])
def test_every_way_to_get_a_card_uses_the_same_sequence(give_card):
    ClubUserFactory(card_number=f"AQR-{year()}-7341")
    first, second = ClubUserFactory(), ClubUserFactory()

    give_card(first)
    give_card(second)

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.card_number == f"AQR-{year()}-7342"
    assert second.card_number == f"AQR-{year()}-7343"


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


def in_the_book(number, registration=None):
    """Money of somebody who had this number. Without the registration nobody knows who."""
    return MoneyMovement.objects.create(
        kind="received",
        amount=50,
        moved_at=timezone.now(),
        member_number=number,
        registration=registration,
    )


@pytest.mark.django_db
def test_a_number_in_the_book_of_the_money_is_not_given_again():
    # Written by hand or by an old generator, and its member is gone: no sequence knows it.
    in_the_book(f"AQR-{year()}-0007")
    in_the_book("")
    in_the_book("2019-0099")

    assert generate_card_number() == f"AQR-{year()}-0008"


@pytest.mark.django_db
def test_the_highest_number_counts_wherever_it_is():
    ClubUserFactory(card_number=f"AQR-{year()}-0012")
    in_the_book(f"AQR-{year()}-0007")

    assert generate_card_number() == f"AQR-{year()}-0013"


def typed(member, number):
    """What a form with the number answers."""
    form = modelform_factory(ClubUser, fields=["card_number"])({"card_number": number}, instance=member)
    form.is_valid()
    return form.errors


@pytest.mark.django_db
@pytest.mark.parametrize("member", [ClubUserFactory, ClubUser], ids=["a member", "a new member"])
@pytest.mark.parametrize("is_known", [True, False], ids=["with", "without"])
def test_a_number_of_the_book_cannot_be_typed_for_somebody_else(member, is_known):
    gone = ClubUserFactory(first_name="Ada", last_name="Rossi", card_number="RC-0042")
    in_the_book("RC-0042", EventRegistrationFactory(user=gone) if is_known else None)
    ClubUser.objects.filter(pk=gone.pk).update(card_number=None)

    errors = typed(member(), "RC-0042")

    assert list(errors) == ["card_number"]
    assert "book of the money" in str(errors)
    assert "Ada" not in str(errors) and "Rossi" not in str(errors)


@pytest.mark.django_db
def test_members_keep_their_own_number():
    member = ClubUserFactory(card_number="RC-0042")
    in_the_book("RC-0042", EventRegistrationFactory(user=member))
    assert not typed(member, "RC-0042")

    # They had it before another one, and staff give it back.
    ClubUser.objects.filter(pk=member.pk).update(card_number="RC-0050")
    assert not typed(ClubUser.objects.get(pk=member.pk), "RC-0042")


@pytest.mark.django_db
def test_a_number_that_a_member_already_has_stops_nobody():
    """Two people had it, from before the rule: the form saves everything else."""
    in_the_book("RC-0042")

    assert not typed(ClubUserFactory(card_number="RC-0042"), "RC-0042")


@pytest.mark.django_db
def test_a_form_without_the_number_says_nothing_about_it():
    in_the_book("RC-0042")
    member = ClubUser(card_number="RC-0042")

    assert modelform_factory(ClubUser, fields=["first_name"])({"first_name": "Bo"}, instance=member).is_valid()


@pytest.mark.django_db
def test_many_members_can_have_no_number():
    in_the_book("")

    assert not typed(ClubUserFactory(card_number="RC-0042"), "")


@pytest.mark.django_db
def test_new_card_changes_the_number_only_when_asked():
    member = ClubUserFactory(card_number="2024-0007", membership_date=date(2024, 1, 1))

    member.issue_card()
    member.save()
    assert member.card_number == "2024-0007"

    member.issue_card(force_new=True)
    assert member.card_number == f"AQR-{year()}-0001"


@pytest.mark.django_db
@pytest.mark.parametrize("number", ["AQR-{y}-abc", "AQR-{y}-", "AQR-{y}-1-2", "AQR-{y}-12345678901"])
def test_numbers_typed_by_hand_do_not_break_the_sequence(number):
    ClubUserFactory(card_number=number.format(y=year()))

    assert generate_card_number() == f"AQR-{year()}-0001"


@pytest.mark.django_db
def test_prefix_comes_from_the_site_settings():
    member = ClubUserFactory()
    member.issue_card()
    set_prefix("MCR")

    assert generate_card_number() == f"MCR-{year()}-0001"
    member.refresh_from_db()
    assert member.card_number == f"AQR-{year()}-0001"

    set_prefix("")
    assert generate_card_number() == f"{year()}-0001"


@pytest.mark.django_db
@pytest.mark.parametrize("prefix", ["M C", "M-C", "È", "<b>"])
def test_prefix_takes_only_letters_and_digits(prefix):
    with pytest.raises(ValidationError):
        set_prefix(prefix)


@pytest.mark.django_db
def test_works_without_a_default_site():
    Site.objects.all().delete()

    assert generate_card_number() == f"AQR-{year()}-0001"


def test_parallel_requests_get_different_numbers(in_threads, monkeypatch):
    monkeypatch.setattr(utils, "card_number_prefix", lambda: "PARALLEL")

    def five_numbers():
        return [generate_card_number(2099) for _ in range(5)]

    try:
        numbers = sum(in_threads(*[five_numbers] * 8), [])
    finally:
        in_threads(CardNumberSequence.objects.filter(prefix="PARALLEL").delete)

    assert sorted(numbers) == [f"PARALLEL-2099-{n:04d}" for n in range(1, 41)]
