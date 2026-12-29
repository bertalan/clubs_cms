"""Limits on the password forms of Wagtail that are not logins."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils.html import escape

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
def ask_reset(client, staff_user):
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
