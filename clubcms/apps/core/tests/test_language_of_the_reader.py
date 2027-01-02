"""Who reads in English with an Italian browser stays in English: logo, Home, login, logout."""

import pytest
from allauth.account.models import EmailAddress
from bs4 import BeautifulSoup
from django.test import Client
from django.urls import reverse
from django.utils.translation import override
from wagtail.models import Locale, Page

from apps.factories import ClubUserFactory, EventPageFactory
from apps.members.models import MembersAreaPage

pytestmark = pytest.mark.django_db

PASSWORD = "a long password 42"
FOREIGN = ["https://evil.example/", "//evil.example/", "/\\evil.example", "javascript:alert(1)"]


@pytest.fixture(autouse=True)
def italian():
    Locale.objects.get_or_create(language_code="it")


@pytest.fixture
def client():
    return Client(headers={"accept-language": "it"})


@pytest.fixture
def member():
    user = ClubUserFactory(username="ada", password=PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def address(name, language="en"):
    with override(language):
        return reverse(name)


def homes(response):
    """Where the logo and the first entry of the breadcrumb go."""
    soup = BeautifulSoup(response.content, "html.parser")
    return [
        soup.select_one(selector)["href"]
        for selector in (".site-nav__logo", ".breadcrumbs__link")
    ]


def log_in(client, member, language="en", **data):
    return client.post(
        address("account_login", language),
        {"login": member.username, "password": PASSWORD, **data},
    )


def test_the_logo_and_home_stay_in_the_language_of_the_page(client):
    page = EventPageFactory()

    assert homes(client.get(page.url)) == ["/en/", "/en/"]
    # The page is in English, with the menu in Italian.
    assert homes(client.get(f"/it{page.url}")) == ["/it/", "/it/"]


def test_the_login_of_the_members_area_opens_it(client, member):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    page = BeautifulSoup(client.get(area.url).content, "html.parser")
    link = page.select_one(f'main a[href^="{address("account_login")}"]')

    after = client.get(link["href"])
    target = BeautifulSoup(after.content, "html.parser").select_one("main [name=next]")

    assert log_in(client, member, next=target["value"]).url == area.url
    # Then it opens the card, as for who is logged in already
    assert client.get(area.url).url == area.url + "card/"


@pytest.mark.parametrize("language", ["en", "it"])
def test_after_the_login_and_the_logout(language, member):
    client = Client(headers={"accept-language": "it" if language == "en" else "en"})
    home = f"/{language}/"

    assert log_in(client, member, language).url == home
    page = client.get(home)
    assert page.status_code == 200
    assert BeautifulSoup(page.content, "html.parser").html["lang"] == language

    question = BeautifulSoup(client.get(address("account_logout", language)).content, "html.parser")
    assert question.select_one(".auth-switch a")["href"] == home
    assert client.post(address("account_logout", language)).url == home
    assert "_auth_user_id" not in client.session


@pytest.mark.parametrize("next_", FOREIGN)
def test_an_address_of_another_site_is_ignored(client, member, next_):
    assert log_in(client, member, next=next_).url == "/en/"
    assert client.post(address("account_logout"), {"next": next_}).url == "/en/"


def test_the_page_that_asked_for_the_login_still_wins(client, member):
    assert log_in(client, member, next="/it/eventi/").url == "/it/eventi/"
