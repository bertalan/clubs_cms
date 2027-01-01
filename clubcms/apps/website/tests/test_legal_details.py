"""The legal name and the tax number of the club: optional, at the bottom of every page."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Site

from apps.factories import ContactPageFactory
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db


def legal_line(client, **values):
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    SiteSettings.objects.filter(pk=site_settings.pk).update(**values)
    page = BeautifulSoup(client.get(ContactPageFactory().url).content, "html.parser")
    assert page.select_one("footer.site-footer")
    line = page.select_one(".site-footer__legal")
    return line and " ".join(line.get_text().split())


@pytest.mark.parametrize(
    "values, text",
    [
        (
            {"legal_name": "Testville Riders Association", "tax_number": "90012345678"},
            "Testville Riders Association – Tax number: 90012345678",
        ),
        ({"legal_name": "Testville Riders Association"}, "Testville Riders Association"),
        ({"tax_number": "90012345678"}, "Tax number: 90012345678"),
        ({}, None),
    ],
)
def test_the_footer_shows_only_what_the_club_wrote(client, values, text):
    assert legal_line(client, **values) == text


def test_the_club_writes_them_in_the_site_settings(admin_client):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.for_site(site)

    page = admin_client.get(f"/admin/settings/website/sitesettings/{site.pk}/")

    html = BeautifulSoup(page.content, "html.parser")
    for name in ("legal_name", "tax_number"):
        assert not html.find("input", id=f"id_{name}").has_attr("required")
