"""A visitor of a demo site enters as a member without registering."""

from datetime import timedelta
from importlib import import_module

import pytest
from allauth.mfa.models import Authenticator
from django.contrib.auth.models import Group, Permission
from django.shortcuts import resolve_url
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.factories import ClubUserFactory

pytestmark = pytest.mark.django_db

BUTTON = "Try as a member"


@pytest.fixture(autouse=True)
def demo(settings):
    settings.DEMO_SITE = True
    return settings


@pytest.fixture()
def marco():
    return demo_member("demo_marco")


def demo_member(username, **changes):
    expiry = timezone.localdate() + timedelta(days=30)
    return ClubUserFactory(**{"username": username, "membership_expiry": expiry} | changes)


def enter(client, **data):
    return client.post(reverse("demo_enter"), data)


def who(client):
    return client.session.get("_auth_user_id")


def test_the_button_logs_in_a_demo_member(client, marco):
    page = client.get(reverse("account_login"))
    assert BUTTON in page.text and "demo_marco" not in page.text

    response = enter(client)

    assert response.status_code == 302 and response.url == "/en/"
    assert who(client) == str(marco.pk)


def test_it_goes_back_to_the_page_that_asked(client, marco):
    login = client.get(reverse("account_login"), {"next": "/en/members/"})
    assert login.text.count('name="next" value="/en/members/"') == 2  # and the other form

    assert enter(client, next="/en/members/").url == "/en/members/"
    client.logout()
    assert enter(client, next="https://evil.example/").url == "/en/"


def test_it_needs_a_token_and_a_post(marco):
    client = Client(enforce_csrf_checks=True)

    assert enter(client).status_code == 403
    assert client.get(reverse("demo_enter")).status_code == 405
    assert who(client) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"is_superuser": True},
        {"is_staff": True},
        {"is_active": False},
        {"membership_expiry": timezone.localdate() - timedelta(days=1)},
        {"username": "marco"},
    ],
)
def test_it_never_logs_in_anybody_else(client, changes):
    demo_member(**{"username": "demo_marco"} | changes)

    response = enter(client)

    assert who(client) is None
    assert response.url == reverse("account_login")
    assert "demo members are not there now" in client.get(response.url).text


@pytest.mark.parametrize("what", ["group", "permission"])
def test_it_never_logs_in_somebody_with_rights(client, marco, what):
    if what == "group":
        marco.groups.add(Group.objects.first())
    else:
        marco.user_permissions.add(Permission.objects.first())
    giulia = demo_member("demo_giulia")

    enter(client)

    assert who(client) == str(giulia.pk)


def test_who_is_inside_stays_the_same(client, marco):
    owner = ClubUserFactory(is_superuser=True)
    client.force_login(owner)

    enter(client)

    assert who(client) == str(owner.pk)


@pytest.mark.parametrize("address", ["#top", "?a=1", "members/", "members", "http://[club"])
def test_what_is_not_a_whole_address_leads_home(client, marco, demo, address):
    home = resolve_url(demo.LOGIN_REDIRECT_URL)

    assert enter(client, next=address).url == home
    assert who(client) == str(marco.pk)
    assert enter(client, next=address).url == home  # inside already


def test_an_address_with_its_site_still_counts(client, marco):
    assert enter(client, next="http://testserver/en/members/").url == "http://testserver/en/members/"


def test_nobody_locks_the_others_out(client, marco):
    """Also when somebody already changed the member."""
    enter(client)
    other = Client()
    marco.set_password("changed")
    marco.email = "someone@example.com"
    marco.save()

    enter(other)

    assert who(other) == str(marco.pk)


# Every page of allauth. A new one of a later version must be in one of the two lists.
CLOSED = {
    "account_signup",
    "account_email",
    "account_change_password",
    "account_set_password",
    "account_reset_password",
    "account_reset_password_done",
    "account_reset_password_from_key",
    "account_reset_password_from_key_done",
    "socialaccount_signup",
    "socialaccount_connections",
}
OPEN = {
    "account_login",
    "account_logout",
    "account_inactive",
    # They ask again for the password that the visitors do not have.
    "account_reauthenticate",
    "account_request_reauthentication_code",
    "account_confirm_reauthentication_code",
    # They need a key or a code from an email, and none leaves.
    "account_email_verification_sent",
    "account_confirm_email",
    "account_confirm_login_code",
    # Only a text
    "socialaccount_login_cancelled",
    "socialaccount_login_error",
    # Old addresses that lead to the pages above
    "social/login/cancelled/",
    "social/login/error/",
    "social/signup/",
    "social/connections/",
    # Two-step verification. A demo member cannot turn it on, and has nothing to remove.
    "mfa_index",
    "mfa_authenticate",
    "mfa_reauthenticate",
    "mfa_activate_totp",
    "mfa_deactivate_totp",
    "mfa_list_webauthn",
    "mfa_add_webauthn",
    "mfa_edit_webauthn",
    "mfa_remove_webauthn",
    "mfa_reauthenticate_webauthn",
    "mfa_view_recovery_codes",
    "mfa_generate_recovery_codes",
    "mfa_download_recovery_codes",
}


def names(patterns):
    for pattern in patterns:
        if hasattr(pattern, "url_patterns"):
            yield from names(pattern.url_patterns)
        else:
            yield pattern.name or str(pattern.pattern)


def test_every_page_of_allauth_is_closed_or_open_on_purpose():
    assert set(names(import_module("allauth.urls").urlpatterns)) == CLOSED | OPEN


@pytest.mark.parametrize("name", sorted(CLOSED))
@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("is_inside", [True, False])
def test_the_pages_that_take_an_account_are_closed(client, marco, name, method, is_inside):
    if is_inside:
        client.force_login(marco)
    kwargs = {"uidb36": "1", "key": "a-b"} if name.endswith("from_key") else {}

    response = getattr(client, method)(reverse(name, kwargs=kwargs))

    assert response.status_code == 403
    assert "Here nobody can create an account" in response.text
    assert (BUTTON in response.text) != is_inside


@pytest.mark.parametrize(
    "name", ["mfa_activate_totp", "mfa_add_webauthn", "mfa_generate_recovery_codes"]
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_demo_member_cannot_get_a_second_step(client, marco, name, method):
    """The first phone would lock out all the other visitors."""
    enter(client)

    response = client.generic(method, reverse(name), content_type="application/x-www-form-urlencoded")

    assert response.status_code in (302, 403)
    assert not Authenticator.objects.exists()


def test_a_superuser_can_still_change_the_password(client):
    client.force_login(ClubUserFactory(is_superuser=True))

    assert client.get(reverse("account_change_password")).status_code == 200


def test_the_login_page_does_not_offer_closed_pages(client):
    html = client.get(reverse("account_login")).text

    assert reverse("account_signup") not in html
    assert reverse("account_reset_password") not in html


def test_other_sites_have_none_of_this(demo, client, marco):
    demo.DEMO_SITE = False

    assert enter(client).status_code == 404
    assert client.get(reverse("demo_enter")).status_code == 404
    assert who(client) is None
    login = client.get(reverse("account_login")).text
    assert BUTTON not in login and reverse("account_signup") in login
    assert client.get(reverse("account_signup")).status_code == 200
