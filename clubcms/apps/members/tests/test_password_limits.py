"""Limits on the password forms of Wagtail that are not logins."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils.html import escape
from wagtail.models import Collection, CollectionViewRestriction, Page, PageViewRestriction

pytestmark = pytest.mark.django_db

PROXY = "127.0.0.1"
LIMIT = 2
ADDRESS = "203.0.113.1"
OTHER_ADDRESS = "203.0.113.2"


@pytest.fixture(autouse=True)
def trusted_proxy(settings):
    settings.TRUSTED_PROXY_IPS = [PROXY]


# ---------------------------------------------------------------------------
# /admin/password_reset/
# ---------------------------------------------------------------------------


@pytest.fixture
def staff_user():
    return get_user_model().objects.create_superuser(
        "boss", "boss@example.com", "right-password"
    )


@pytest.fixture
def ask_reset(client, staff_user, run_jobs):
    """Ask for a reset link; return "sent", or the code of the error shown."""

    def attempt(email, address=ADDRESS):
        response = client.post(
            reverse("wagtailadmin_password_reset"),
            {"email": email},
            REMOTE_ADDR=PROXY,
            HTTP_X_REAL_IP=address,
        )
        if response.status_code == 302:
            assert response["Location"] == reverse("wagtailadmin_password_reset_done")
            assert run_jobs() == 1
            return "sent"
        [error] = response.context["form"].non_field_errors().as_data()
        assert escape(error.messages[0]) in response.content.decode()
        return error.code

    return attempt


# The answers must be the same whether the address belongs to somebody or not.
@pytest.mark.parametrize(
    "email, mails", [("boss@example.com", LIMIT), ("nobody@example.com", 0)]
)
def test_admin_reset_limit_per_target(ask_reset, settings, mailoutbox, email, mails):
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": f"100/m/ip,{LIMIT}/m/key"}

    # From a new address each time: only the limit per target can trigger.
    answers = [ask_reset(email, f"203.0.113.{n}") for n in range(LIMIT + 1)]

    assert answers == ["sent"] * LIMIT + ["rate_limited"]
    assert len(mailoutbox) == mails


def test_admin_reset_limit_per_target_counts_every_spelling(
    ask_reset, settings, mailoutbox
):
    """Django also finds the account with a long s, which lower() keeps."""
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": f"100/m/ip,{LIMIT}/m/key"}

    for email in ["BOSS@example.com", "bo\u017fs@example.com", "bos\u017f@example.com"]:
        ask_reset(email)

    assert len(mailoutbox) == LIMIT


def test_admin_reset_limit_per_visitor(ask_reset, settings, mailoutbox):
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": f"{LIMIT}/m/ip,100/m/key"}
    for n in range(LIMIT):
        assert ask_reset(f"nobody{n}@example.com") == "sent"

    assert ask_reset("boss@example.com") == "rate_limited"
    assert ask_reset("nobody@example.com") == "rate_limited"
    assert mailoutbox == []
    assert ask_reset("boss@example.com", OTHER_ADDRESS) == "sent"
    assert len(mailoutbox) == 1


def test_admin_and_member_reset_count_on_the_same_limit(
    client, ask_reset, settings, mailoutbox
):
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": f"100/m/ip,{LIMIT}/m/key"}
    for _ in range(LIMIT):
        assert ask_reset("boss@example.com") == "sent"

    response = client.post(
        reverse("account_reset_password"), {"email": "boss@example.com"}
    )

    assert response.status_code == 429
    assert len(mailoutbox) == LIMIT


# ---------------------------------------------------------------------------
# Shared password of private pages and private document collections
# ---------------------------------------------------------------------------


def restrict_page():
    page = Page.objects.get(depth=2)
    restriction = PageViewRestriction.objects.create(
        page=page, restriction_type="password", password="right-password"
    )
    return restriction, "wagtailcore_authenticate_with_password", [
        restriction.pk,
        page.pk,
    ]


def restrict_collection():
    restriction = CollectionViewRestriction.objects.create(
        collection=Collection.get_first_root_node(),
        restriction_type="password",
        password="right-password",
    )
    return restriction, "wagtaildocs_authenticate_with_password", [restriction.pk]


@pytest.fixture(params=[restrict_page, restrict_collection])
def restrict(request):
    return request.param


@pytest.fixture
def unlock(client):
    """Send the shared password; return "in", or the error shown."""

    def attempt(restricted, password, address=ADDRESS):
        restriction, view, args = restricted
        client.session.flush()
        response = client.post(
            reverse(view, args=args),
            {"password": password, "return_url": "/wanted/"},
            REMOTE_ADDR=PROXY,
            HTTP_X_REAL_IP=address,
        )
        passed = client.session.get(restriction.passed_view_restrictions_session_key)
        if response.status_code == 302:
            assert response["Location"] == "/wanted/"
            assert passed == [restriction.pk]
            return "in"
        assert not passed
        content = response.content.decode()
        assert 'value="/wanted/"' in content
        [error] = response.context["form"].errors["password"]
        assert escape(error) in content
        return error

    return attempt


WRONG = "The password you have entered is not correct. Please try again."
BLOCKED = "Too many failed login attempts. Try again later."


def test_shared_password_is_refused_while_blocked(settings, restrict, unlock):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"100/m/ip,{LIMIT}/m/key"}
    restricted = restrict()
    for _ in range(LIMIT):
        assert unlock(restricted, "wrong") == WRONG

    assert unlock(restricted, "wrong") == BLOCKED
    assert unlock(restricted, "right-password") == BLOCKED
    assert unlock(restricted, "right-password", OTHER_ADDRESS) == "in"


def test_shared_password_limit_is_per_restriction(settings, restrict, unlock):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"100/m/ip,{LIMIT}/m/key"}
    first, second = restrict(), restrict()
    for _ in range(LIMIT + 1):
        unlock(first, "wrong")

    assert unlock(second, "right-password") == "in"


def test_shared_password_counts_on_the_address_limit(settings, restrict, unlock):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"{LIMIT}/m/ip"}
    for _ in range(LIMIT):
        assert unlock(restrict(), "wrong") == WRONG

    assert unlock(restrict(), "right-password") == BLOCKED


def test_right_shared_password_does_not_count(settings, restrict, unlock):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"{LIMIT}/m/ip,{LIMIT}/m/key"}
    restricted = restrict()

    assert [unlock(restricted, "right-password") for _ in range(4)] == ["in"] * 4


def test_page_id_and_language_do_not_open_a_new_count(settings, client, unlock):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": f"100/m/ip,{LIMIT}/m/key"}
    restriction, view, args = restrict_page()
    other_page = Page.objects.get(depth=1)
    for _ in range(LIMIT):
        assert unlock((restriction, view, args), "wrong") == WRONG

    assert unlock((restriction, view, [args[0], other_page.pk]), "wrong") == BLOCKED
    url = reverse(view, args=args).replace("/en/", "/it/", 1)
    response = client.post(
        url,
        {"password": "right-password", "return_url": "/wanted/"},
        REMOTE_ADDR=PROXY,
        HTTP_X_REAL_IP=ADDRESS,
    )
    assert response.status_code == 200
    assert "Troppi tentativi di accesso" in response.content.decode()


def test_password_form_still_opens(client, restrict):
    _, view, args = restrict()

    response = client.get(reverse(view, args=args))

    assert response.status_code == 200
    assert not response.context["form"].errors
