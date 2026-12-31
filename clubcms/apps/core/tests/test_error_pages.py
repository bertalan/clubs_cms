"""The pages for a wrong address and for an error of the site. The tests run with DEBUG off."""

import re

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.urls import get_resolver
from django.utils import translation
from wagtail.models import Page, Site

from apps.core import views, views_errors
from apps.factories import ClubUserFactory
from apps.website.models import SiteSettings

LANGUAGES = [code for code, name in settings.LANGUAGES]


@pytest.fixture
def broken(client, monkeypatch):
    """A client of a site where /robots.txt and the pages of Wagtail raise an error."""

    def fail(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(views.RobotsTxtView, "get", fail)
    monkeypatch.setattr(Page, "route_for_request", fail)
    client.raise_request_exception = False
    return client


def soup(response):
    return BeautifulSoup(response.content, "html.parser")


# ── A wrong address ───────────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_a_wrong_address_has_the_look_of_the_site(client, language):
    assert not settings.DEBUG
    SiteSettings.objects.create(site=Site.objects.get(), site_name="Red Eagles")

    response = client.get(f"/{language}/no/such/page/")

    assert response.status_code == 404
    page = soup(response)
    assert page.html["lang"] == language
    assert page.title.get_text(strip=True).endswith("| Red Eagles")
    assert len(page.select("h1")) == len(page.select("main h1")) == 1
    assert page.select_one("header nav.site-nav") and page.select_one("footer.site-footer")
    assert page.select_one("main a.btn")["href"] == f"/{language}/"


@pytest.mark.django_db
def test_a_wrong_address_is_explained_in_the_language_of_the_visitor(client, add_translations):
    add_translations("it", {"Page not found": "Pagina non trovata"})

    response = client.get("/it/nothing/")

    assert soup(response).h1.get_text(strip=True) == "Pagina non trovata"


@pytest.mark.django_db
def test_a_wrong_address_outside_the_languages(client):
    """The documents and the exchange with other clubs have no language in their address."""
    response = client.get("/documents/999/gone.pdf", headers={"accept-language": "de"})

    assert response.status_code == 404
    assert soup(response).html["lang"] == "de"


@pytest.mark.django_db
def test_a_member_keeps_the_menu_on_a_wrong_address(client):
    client.force_login(ClubUserFactory())

    response = client.get("/en/nothing/")

    assert response.status_code == 404
    assert soup(response).select_one(".site-nav__user-menu")


@pytest.mark.django_db
@pytest.mark.parametrize("without", [Page, Site, SiteSettings])
def test_a_wrong_address_on_an_empty_site(client, without):
    if without is Page:
        Page.objects.filter(depth__gt=1).delete()
    else:
        without.objects.all().delete()

    response = client.get("/en/nothing/")

    assert response.status_code == 404
    page = soup(response)
    assert page.h1.get_text(strip=True) == page.title.get_text(strip=True) == "Page not found"
    assert page.select_one("main a.btn")["href"] == "/en/"


# ── An error of the site ──────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_an_error_has_a_page_in_the_language_of_the_address(broken, language):
    assert not settings.DEBUG

    response = broken.get(f"/{language}/news/")

    assert response.status_code == 500
    page = soup(response)
    assert page.html["lang"] == language
    assert page.title.get_text(strip=True) == page.select_one("main h1").get_text(strip=True)
    assert page.select_one("main a")["href"] == f"/{language}/"
    assert "secret detail" not in response.content.decode()


@pytest.mark.parametrize(
    "path, headers, cookies, expected",
    [
        ("/robots.txt", {"accept-language": "fr"}, {}, "fr"),
        ("/robots.txt", {"accept-language": "fr"}, {settings.LANGUAGE_COOKIE_NAME: "es"}, "es"),
        ("/it/news/", {"accept-language": "fr"}, {}, "it"),
        ("/robots.txt", {"accept-language": "pt"}, {}, "en"),
    ],
)
def test_the_page_of_an_error_reads_only_the_request(rf, path, headers, cookies, expected):
    """
    Without the database (this test cannot use it), and whatever language is active: the
    error can come before the middleware that sets it.
    """
    request = rf.get(path, headers=headers)
    request.COOKIES.update(cookies)

    with translation.override("de"):
        response = get_resolver().resolve_error_handler(500)(request)

    assert response.status_code == 500
    assert soup(response).html["lang"] == expected


def test_the_page_of_an_error_depends_on_no_other_file(rf):
    content = views_errors.server_error(rf.get("/en/")).content.decode()

    assert not re.search(r"<link|<script|src=|url\(|@import", content)
    source = (settings.BASE_DIR / "templates/500.html").read_text()
    assert re.findall(r"\{% load (.*?) %\}", source) == ["i18n"]
    assert "{% extends" not in source and "{% include" not in source


def test_the_page_of_an_error_survives_broken_translations(rf, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("no catalog")

    monkeypatch.setattr(views_errors, "get_language_from_request", fail)

    response = views_errors.server_error(rf.get("/it/"))

    assert response.status_code == 500
    page = soup(response)
    assert (page.html["lang"], page.a["href"]) == ("en", "/")
    assert page.h1.get_text(strip=True) == "Something went wrong"
