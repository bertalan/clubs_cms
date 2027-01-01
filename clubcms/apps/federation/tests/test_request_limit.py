"""The requests of a partner in one hour, also when they arrive together."""

import time
from threading import Barrier

import pytest
from django.core.cache import cache

from apps.factories import FederatedClubFactory
from apps.federation.api import views

pytestmark = pytest.mark.django_db


def test_requests_that_arrive_together_are_all_counted(in_threads, monkeypatch):
    monkeypatch.setattr(views, "FEDERATION_RATE_LIMIT", 3)
    [club] = in_threads(FederatedClubFactory)
    together = Barrier(6)

    def request():
        together.wait(timeout=10)
        return views._rate_limit_check(club)

    try:
        refused = in_threads(*[request] * 6)
    finally:
        in_threads(club.delete, cache.clear)

    assert sorted(refused) == [False] * 3 + [True] * 3


def test_each_club_has_its_own_hour(monkeypatch):
    monkeypatch.setattr(views, "FEDERATION_RATE_LIMIT", 1)
    now = time.time()
    monkeypatch.setattr(views.time, "time", lambda: now)
    club, other = FederatedClubFactory.create_batch(2)

    assert [views._rate_limit_check(club) for _ in range(2)] == [False, True]
    assert not views._rate_limit_check(other)

    now += views.FEDERATION_RATE_WINDOW
    assert not views._rate_limit_check(club)
