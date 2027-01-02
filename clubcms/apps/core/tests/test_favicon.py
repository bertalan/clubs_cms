"""``/favicon.ico`` is the address where browsers look when a page names no icon."""

import pytest
from django.db import connection
from django.templatetags.static import static
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from wagtail.models import Site

from apps.factories import ImageFactory
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db


@pytest.fixture
def club():
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


def _save(club, **fields):
    SiteSettings.objects.filter(pk=club.pk).update(**fields)


def _writes(queries):
    return [q["sql"] for q in queries if not q["sql"].startswith("SELECT")]


def test_the_icon_of_the_app_answers(client, club):
    _save(club, pwa_name="Club", favicon=ImageFactory())  # the pages use the one of the app

    response = client.get("/favicon.ico")

    assert (response.status_code, response.url) == (302, static("pwa/favicon.ico"))
    assert response.headers["Cache-Control"] == "public, max-age=86400"


def test_the_icon_of_the_club_is_the_one_of_its_pages(client, club):
    _save(club, pwa_name="", favicon=ImageFactory())
    page = client.get(reverse("account_login")).content.decode()

    response = client.get("/favicon.ico")

    assert response.url != static("pwa/favicon.ico")
    assert f'<link rel="icon" type="image/png" href="{response.url}">' in page


@pytest.mark.parametrize("has_icon", [True, False])
def test_nothing_is_written(client, club, has_icon):
    """Anybody can ask for it, at any time: also before the first page is open."""
    if has_icon:
        _save(club, pwa_name="", favicon=ImageFactory())
    else:
        club.delete()

    with CaptureQueriesContext(connection) as queries:
        response = client.get("/favicon.ico")

    assert response.url == static("pwa/favicon.ico")
    assert _writes(queries) == []
    assert not response.cookies
