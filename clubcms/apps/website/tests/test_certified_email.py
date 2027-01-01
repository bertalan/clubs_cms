"""The certified email (PEC) of the club: optional, and shown on the contact page only."""

from base64 import b64encode

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Site

from apps.factories import ContactPageFactory
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db

LABEL = "Certified email (PEC)"
ADDRESS = "club@pec.example.com"


def contact_page(client, **values):
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    SiteSettings.objects.filter(pk=site_settings.pk).update(**values)
    response = client.get(ContactPageFactory().url)
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def link_to(page, address):
    """The page hides it from programs: see test_hidden_emails.py."""
    return page.find("a", attrs={"data-email": b64encode(address.encode()).decode()})


@pytest.mark.parametrize("email", ["", "club@example.com"])
def test_the_contact_page_shows_the_address_with_its_name(client, email):
    page = contact_page(client, certified_email=ADDRESS, email=email)

    row = link_to(page, ADDRESS).find_parent("li")
    assert row.get_text(" ", strip=True) == f"{LABEL} Show the certified email"


def test_without_the_address_the_page_says_nothing(client):
    page = contact_page(client, certified_email="", email="club@example.com")

    assert "PEC" not in page.find("main").get_text()
    assert link_to(page, "club@example.com")


def test_the_club_writes_it_in_the_site_settings(admin_client):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.for_site(site)

    page = admin_client.get(f"/admin/settings/website/sitesettings/{site.pk}/")

    field = BeautifulSoup(page.content, "html.parser").find("input", id="id_certified_email")
    assert field["type"] == "email"
    assert not field.has_attr("required")
