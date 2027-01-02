"""The pages of the account ignore a return address that is not one, and go on as without it."""

import pytest
from allauth.account.models import EmailAddress
from django.conf import settings
from django.shortcuts import resolve_url
from django.urls import reverse

from apps.factories import ClubUserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "a long password 42"
NOT_ADDRESSES = ["http://[club", "//[club", "http://club]/"]


@pytest.fixture
def member():
    user = ClubUserFactory(username="ada", password=PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


@pytest.mark.parametrize("address", NOT_ADDRESSES)
@pytest.mark.parametrize("name", ["account_login", "account_signup"])
def test_the_page_opens(client, name, address):
    assert client.get(reverse(name), {"next": address}).status_code == 200


@pytest.mark.parametrize("address", NOT_ADDRESSES)
def test_the_login_and_the_logout_go_home(client, member, address):
    data = {"login": member.username, "password": PASSWORD, "next": address}

    assert client.post(reverse("account_login"), data).url == resolve_url(settings.LOGIN_REDIRECT_URL)
    assert client.session["_auth_user_id"] == str(member.pk)

    answer = client.post(reverse("account_logout"), {"next": address})
    assert answer.url == resolve_url(settings.LOGOUT_REDIRECT_URL)
    assert "_auth_user_id" not in client.session


def test_a_page_of_the_site_still_counts(client, member):
    data = {"login": member.username, "password": PASSWORD, "next": "/en/members/?a=1#card"}

    assert client.post(reverse("account_login"), data).url == "/en/members/?a=1#card"
