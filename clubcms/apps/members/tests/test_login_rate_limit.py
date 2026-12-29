"""
Per-IP limits of django-allauth behind the reverse proxy.

Every request reaches gunicorn from nginx on 127.0.0.1: the limits must count
the address in X-Real-IP, or all the visitors share them and a few wrong logins
lock everybody out. The address must not be one the visitor can choose.
"""

import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db

PROXY = "127.0.0.1"
LIMIT = 2


@pytest.fixture(autouse=True)
def low_limit(settings):
    settings.TRUSTED_PROXY_IPS = [PROXY]
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"{LIMIT}/m/ip"}


@pytest.fixture
def is_blocked(client):
    """Try a wrong login and tell whether the limit refused it."""
    logins = iter(range(100))

    def attempt(remote_addr, **headers):
        response = client.post(
            reverse("account_login"),
            # A new name each time: only the limit per address can trigger.
            {"login": f"nobody{next(logins)}", "password": "wrong"},
            REMOTE_ADDR=remote_addr,
            **headers,
        )
        codes = {e.code for e in response.context["form"].non_field_errors().as_data()}
        assert len(codes) == 1
        return codes == {"too_many_login_attempts"}

    return attempt


def test_limit_triggers_for_one_visitor(is_blocked):
    results = [is_blocked(PROXY, HTTP_X_REAL_IP="203.0.113.1") for _ in range(LIMIT + 1)]
    assert results == [False] * LIMIT + [True]


def test_visitors_behind_the_proxy_do_not_share_the_limit(is_blocked):
    for _ in range(LIMIT + 1):
        is_blocked(PROXY, HTTP_X_REAL_IP="203.0.113.1")
    assert is_blocked(PROXY, HTTP_X_REAL_IP="203.0.113.1")
    assert not is_blocked(PROXY, HTTP_X_REAL_IP="203.0.113.2")


def test_forged_forwarded_for_does_not_open_a_new_limit(is_blocked):
    results = [
        is_blocked(
            PROXY,
            HTTP_X_REAL_IP="203.0.113.1",
            HTTP_X_FORWARDED_FOR=f"198.51.100.{n}, 203.0.113.1",
        )
        for n in range(LIMIT + 1)
    ]
    assert results == [False] * LIMIT + [True]


def test_forged_real_ip_from_an_untrusted_peer_does_not_open_a_new_limit(is_blocked):
    results = [
        is_blocked("203.0.113.9", HTTP_X_REAL_IP=f"198.51.100.{n}")
        for n in range(LIMIT + 1)
    ]
    assert results == [False] * LIMIT + [True]
