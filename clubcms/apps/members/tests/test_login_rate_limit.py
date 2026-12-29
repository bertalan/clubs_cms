"""
Limits on wrong passwords, for every login form of the site.

Member login: the per-IP limits of django-allauth behind the reverse proxy.

Every request reaches gunicorn from nginx on 127.0.0.1: the limits must count
the address in X-Real-IP, or all the visitors share them and a few wrong logins
lock everybody out. The address must not be one the visitor can choose.

The two admins and Wagtail's login for private pages do not use the allauth
views: they check the password in Django forms, which count on the same limits.
"""

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import SESSION_KEY, get_user_model
from django.urls import reverse
from django.utils.html import escape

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


STAFF_LOGINS = ["wagtailadmin_login", "admin:login", "wagtailcore_login"]
ADDRESS = "203.0.113.1"
OTHER_ADDRESS = "203.0.113.2"
PASSWORD = "right-password"


@pytest.fixture
def staff_user():
    """Like createsuperuser: no EmailAddress row, so no verified address."""
    user = get_user_model().objects.create_superuser(
        "boss", "boss@example.com", PASSWORD
    )
    assert not EmailAddress.objects.filter(user=user).exists()
    return user


@pytest.fixture
def login(client, staff_user):
    """Send a login form; return "in", or the code of the error shown."""

    def attempt(view, password, username="boss", address=ADDRESS):
        client.logout()
        response = client.post(
            reverse(view),
            {"username": username, "password": password},
            REMOTE_ADDR=PROXY,
            HTTP_X_REAL_IP=address,
        )
        if SESSION_KEY in client.session:
            return "in"
        [error] = response.context["form"].non_field_errors().as_data()
        assert escape(error.messages[0]) in response.content.decode()
        return error.code

    return attempt


@pytest.mark.parametrize("view", STAFF_LOGINS)
def test_staff_logins_refuse_the_right_password_while_blocked(login, view):
    for _ in range(LIMIT):
        assert login(view, "wrong") == "invalid_login"

    assert login(view, "wrong") == "too_many_login_attempts"
    assert login(view, PASSWORD) == "too_many_login_attempts"


@pytest.mark.parametrize("view", STAFF_LOGINS)
def test_staff_logins_do_not_count_the_right_password(login, view):
    assert [login(view, PASSWORD) for _ in range(LIMIT + 1)] == ["in"] * (LIMIT + 1)


def test_all_logins_count_on_the_same_address_limit(login, is_blocked):
    assert login("wagtailadmin_login", "wrong") == "invalid_login"
    assert login("admin:login", "wrong") == "invalid_login"

    assert login("wagtailcore_login", PASSWORD) == "too_many_login_attempts"
    assert is_blocked(PROXY, HTTP_X_REAL_IP=ADDRESS)


@pytest.mark.parametrize("view", STAFF_LOGINS)
def test_staff_account_limit_blocks_only_the_address_that_failed(
    login, staff_user, settings, view
):
    """A stranger who knows a staff username must not lock its owner out."""
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"100/m/ip,{LIMIT}/m/key"}
    get_user_model().objects.create_superuser("other", "o@example.com", PASSWORD)
    for username in ["boss", "BOSS"]:
        assert login(view, "wrong", username) == "invalid_login"

    assert login(view, PASSWORD) == "too_many_login_attempts"
    assert login(view, PASSWORD, "other") == "in"
    assert login(view, PASSWORD, address=OTHER_ADDRESS) == "in"


def test_member_login_failures_do_not_block_the_staff_account_elsewhere(
    client, login, settings
):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"100/m/ip,{LIMIT}/m/key"}
    for _ in range(LIMIT + 1):
        client.post(
            reverse("account_login"),
            {"login": "boss", "password": "wrong"},
            REMOTE_ADDR=PROXY,
            HTTP_X_REAL_IP=OTHER_ADDRESS,
        )

    assert login("wagtailadmin_login", PASSWORD) == "in"
