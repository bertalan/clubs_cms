"""The pages that say no: 403, 404, 429 and 500. The tests run with DEBUG off."""

import json
import re

import pytest
from allauth.core.ratelimit import respond_429
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.middleware import csrf
from django.test import Client
from django.urls import get_resolver, reverse
from django.utils import translation
from wagtail.models import Page, Site

from apps.core import views, views_errors
from apps.core.exceptions import AccessDenied
from apps.core.models import ContributionsPage
from apps.factories import ClubUserFactory, ExternalEventFactory
from apps.federation.models import FederationInfoPage
from apps.mutual_aid.models import MutualAidPage
from apps.website.models import GalleryPage, SiteSettings

LANGUAGES = [code for code, name in settings.LANGUAGES]
JSON = "application/json"
# How a script says that it reads JSON
SCRIPTS = [{"accept": JSON}, {"x-requested-with": "XMLHttpRequest"}]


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


# ── Who may not enter ─────────────────────────────────────────────────────


@pytest.fixture
def refuse(client, monkeypatch):
    """Opens a page that raises ``error``, as a visitor with these headers."""

    def visit(error, **headers):
        def fail(*args, **kwargs):
            raise error

        monkeypatch.setattr(views.RobotsTxtView, "get", fail)
        return client.get("/robots.txt", headers=headers)

    return visit


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_a_refusal_has_the_look_and_the_language_of_the_site(refuse, language):
    SiteSettings.objects.create(site=Site.objects.get(), site_name="Red Eagles")

    response = refuse(PermissionDenied(), **{"accept-language": language})

    assert response.status_code == 403
    page = soup(response)
    assert page.html["lang"] == language
    assert page.title.get_text(strip=True).endswith("| Red Eagles")
    assert len(page.select("h1")) == len(page.select("main h1")) == 1
    assert page.select_one("header nav.site-nav") and page.select_one("footer.site-footer")
    assert page.select_one("main a.btn")["href"] == f"/{language}/"


@pytest.mark.django_db
def test_a_refusal_tells_only_a_reason_written_for_the_visitor(refuse):
    """The libraries write theirs for the developers, and in English."""
    page = soup(refuse(PermissionDenied("No token in post body")))
    assert "No token" not in page.get_text()
    assert "You do not have permission to open this page." in page.main.get_text()

    page = soup(refuse(AccessDenied("Only for <b>staff</b>")))
    assert "Only for <b>staff</b>" in page.main.get_text()
    assert not page.main.select("b")


@pytest.mark.django_db
@pytest.mark.parametrize("headers", SCRIPTS)
def test_a_script_reads_a_refusal_as_json(refuse, headers):
    response = refuse(AccessDenied("Only for staff"), **headers)

    assert (response.status_code, response.json()) == (403, {"error": "Only for staff"})


@pytest.fixture
def pages(all_functions_on):
    """The address of a route of a new page of each kind."""
    home = Page.objects.get(depth=2)
    models = [GalleryPage, ContributionsPage, FederationInfoPage, MutualAidPage]
    added = {
        model: home.add_child(instance=model(title=model.__name__, slug=model.__name__.lower()))
        for model in models
    }

    def address(model, route, *args):
        return added[model].url + added[model].reverse_subpage(route, args=args)

    return address


@pytest.fixture
def member_without_uploads(active_member):
    active_member.products.update(grants_upload=False)
    return active_member


SENDERS = (
    "Only members with an active membership can send contributions. "
    "Your account has no membership."
)
PHOTOS = SENDERS.replace("contributions", "photos")
HELPERS = SENDERS.replace("send contributions", "see who can help near you")
NO_CARD = "Your account has no membership."
INTEREST = f"Only active members can express interest in partner events. {NO_CARD}"
COMMENTS = f"Only active members can post comments. {NO_CARD}"
UPLOADERS = "Your membership does not include gallery upload privileges."
STAFF = "Staff only."
PARTNERS = "Only partner owners and staff can verify members."


@pytest.mark.django_db
@pytest.mark.parametrize(
    "who, reason, route",
    [
        ("inactive_user", PHOTOS, (GalleryPage, "upload_photo")),
        ("member_without_uploads", UPLOADERS, (GalleryPage, "upload_photo")),
        ("active_member", STAFF, (GalleryPage, "moderation_queue")),
        ("active_member", STAFF, (GalleryPage, "approve_photo", 1)),
        ("active_member", STAFF, (GalleryPage, "reject_photo", 1)),
        ("inactive_user", SENDERS, (ContributionsPage, "submit_contribution")),
        ("inactive_user", HELPERS, (MutualAidPage, "contact_form", 1)),
        ("inactive_user", INTEREST, (FederationInfoPage, "set_interest")),
        ("inactive_user", COMMENTS, (FederationInfoPage, "add_comment")),
        ("active_member", PARTNERS, None),
    ],
)
def test_a_closed_page_says_who_can_open_it(client, pages, request, who, reason, route):
    client.force_login(request.getfixturevalue(who))
    if route is None:
        url = reverse("website:verify_member")
    elif route[0] is FederationInfoPage:
        event = ExternalEventFactory()
        url = pages(*route, event.source_club.short_code, event.pk)
    else:
        url = pages(*route)

    response = client.post(url)

    assert response.status_code == 403
    page = soup(response)
    assert page.h1.get_text(strip=True) == "Access denied"
    assert [text.get_text(strip=True) for text in page.select(".auth-card p")][0] == reason
    assert page.select_one("footer.site-footer")


# ── A form without its token ──────────────────────────────────────────────

CSRF_REASONS = [text for name, text in vars(csrf).items() if name.startswith("REASON_")]


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_a_form_open_too_long_says_what_to_do(language):
    strict = Client(enforce_csrf_checks=True)
    with translation.override(language):
        url = reverse("account_login")

    response = strict.post(url, {"login": "ada", "password": "secret"})

    assert response.status_code == 403
    page = soup(response)
    assert page.html["lang"] == language
    assert page.select_one("header nav.site-nav") and page.select_one("footer.site-footer")
    assert len(page.select("main h1")) == 1
    assert not [reason for reason in CSRF_REASONS if reason in response.content.decode()]
    assert "CSRF" not in page.get_text() and "DEBUG" not in page.get_text()


@pytest.mark.django_db
def test_a_form_open_too_long_names_the_two_causes():
    strict = Client(enforce_csrf_checks=True)

    text = soup(strict.post("/en/account/login/")).main.get_text(" ", strip=True)

    for part in ["The form was not sent", "open too long", "cookies", "reload the page"]:
        assert part in text


def test_the_technical_reason_is_only_for_who_develops(rf, settings):
    settings.DEBUG = True

    response = views_errors.csrf_failure(rf.post("/"), reason=csrf.REASON_NO_CSRF_COOKIE)

    assert response.status_code == 403
    assert csrf.REASON_NO_CSRF_COOKIE in response.content.decode()


@pytest.mark.django_db
def test_a_script_without_the_token_reads_json():
    """The page with the notifications sends JSON, and no header asks for JSON back."""
    strict = Client(enforce_csrf_checks=True)

    response = strict.post(reverse("notifications:push_subscribe"), {}, content_type=JSON)

    assert response.status_code == 403
    assert "reload the page" in response.json()["error"]


# ── Too many requests ─────────────────────────────────────────────────────


@pytest.fixture
def ask_too_often(client, settings):
    """The answer to who asks for a new password once more than allowed."""
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": "1/m/ip"}

    def ask(language="en", **headers):
        with translation.override(language):
            url = reverse("account_reset_password")
        assert client.post(url, {"email": "ada@example.com"}).status_code == 302
        return client.post(url, {"email": "ada@example.com"}, headers=headers)

    return ask


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_too_many_requests_have_a_page(ask_too_often, language):
    response = ask_too_often(language)

    assert response.status_code == 429
    page = soup(response)
    assert page.html["lang"] == language
    assert page.select_one("header nav.site-nav") and page.select_one("footer.site-footer")
    assert len(page.select("main h1")) == 1
    assert page.select_one("main a.btn")["href"] == f"/{language}/"


@pytest.mark.django_db
def test_too_many_requests_say_to_wait(ask_too_often):
    page = soup(ask_too_often())

    assert page.h1.get_text(strip=True) == "Too many requests"
    assert "Wait a few minutes" in page.main.get_text()


@pytest.mark.parametrize("headers", SCRIPTS)
def test_a_script_reads_too_many_requests_as_json(rf, headers):
    response = respond_429(rf.get("/", headers=headers))

    assert response.status_code == 429
    assert "Wait a few minutes" in json.loads(response.content)["error"]


# ── A header that cannot be read ──────────────────────────────────────────

# Each of them makes Django raise an error while it reads the header
BROKEN_ACCEPT = {
    "unknown charset": "text/html;a*=nothing''x",
    "too long": f"text/html;a={'x' * 10_000}",
    "parts without order": "text/html;a*=x;a*0=y",
}


@pytest.fixture(params=BROKEN_ACCEPT.values(), ids=BROKEN_ACCEPT)
def broken_accept(request, rf):
    with pytest.raises((ValueError, TypeError)):
        rf.get("/", headers={"accept": request.param}).accepted_types
    return request.param


@pytest.mark.django_db
def test_a_header_that_cannot_be_read_does_not_break_the_page(
    client, refuse, ask_too_often, broken_accept
):
    strict = Client(enforce_csrf_checks=True)
    login = reverse("account_login")
    answers = {
        "Access denied": (403, refuse(PermissionDenied(), accept=broken_accept)),
        "The form was not sent": (403, strict.post(login, headers={"accept": broken_accept})),
        "Page not found": (404, client.get("/en/nothing/", headers={"accept": broken_accept})),
        "Too many requests": (429, ask_too_often(accept=broken_accept)),
    }

    for title, (status, response) in answers.items():
        assert response.status_code == status, title
        assert soup(response).h1.get_text(strip=True) == title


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
