"""A membership request is decided once, also when two people decide together."""

from datetime import timedelta
from functools import partial
from threading import Barrier

import pytest
from django.utils import timezone

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import ClubUser, MembershipRequest

TODAY = timezone.localdate()


@pytest.fixture()
def committed(in_threads):
    """A member and two requests that other connections can see."""

    def create():
        product = ProductFactory(validity_days=100)
        member = ClubUserFactory(
            username="parallel",
            card_number="PARALLEL-1",
            membership_date=TODAY,
            membership_expiry=TODAY + timedelta(days=10),
        )
        requests = [
            MembershipRequest.objects.create(user=member, product=product)
            for _ in range(2)
        ]
        return product, member, requests

    [(product, member, requests)] = in_threads(create)
    yield member, requests
    in_threads(lambda: (member.delete(), product.delete()))


@pytest.fixture()
def decide_together(in_threads):
    """Decide in parallel, everyone with a request read as pending."""

    def run(*decisions):
        ready = Barrier(len(decisions), timeout=20)

        def decide(pk, action):
            request = MembershipRequest.objects.get(pk=pk)
            assert request.status == "pending"
            ready.wait()
            return getattr(request, action)()

        return in_threads(*[partial(decide, *decision) for decision in decisions])

    return run


def days_left(member):
    return (ClubUser.objects.get(pk=member.pk).membership_expiry - TODAY).days


def test_two_approvals_of_a_request_extend_the_membership_once(committed, decide_together):
    member, (request, _) = committed

    results = decide_together((request.pk, "approve"), (request.pk, "approve"))

    assert sorted(results) == [False, True]
    assert days_left(member) == 110


def test_two_requests_of_a_member_approved_together_both_count(committed, decide_together):
    member, (first, second) = committed

    assert decide_together((first.pk, "approve"), (second.pk, "approve")) == [True, True]

    assert days_left(member) == 210


def test_approval_and_refusal_together_give_one_result(committed, decide_together):
    member, (request, _) = committed

    results = decide_together((request.pk, "approve"), (request.pk, "reject"))

    request.refresh_from_db()
    assert sorted(results) == [False, True]
    assert request.status == ("approved" if results[0] else "rejected")
    assert days_left(member) == (110 if results[0] else 10)


def test_approval_and_cancellation_together_give_one_result(committed, decide_together):
    member, (request, _) = committed

    results = decide_together((request.pk, "approve"), (request.pk, "cancel"))

    request.refresh_from_db()
    assert sorted(results) == [False, True]
    assert request.status == ("approved" if results[0] else "cancelled")
    assert days_left(member) == (110 if results[0] else 10)
