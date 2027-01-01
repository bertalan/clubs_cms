"""What surrounds our own pages of the admin: the title at the top."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.factories import ClubUserFactory, NewsletterFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture(autouse=True)
def admin(client):
    user = ClubUserFactory(is_staff=True, is_superuser=True)
    client.force_login(user)
    return user


def read(client, address):
    response = client.get(address)
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("federation_interest_report", "Interest of the partner clubs"),
        ("maintenance_admin", "Maintenance"),
        ("newsletter_send", "Send Newsletter"),
        ("newsletter_preview", "Preview Newsletter"),
    ],
)
def test_the_page_says_its_name_at_the_top(client, name, title):
    """Wagtail shows the last step of the way there: with "Home" only, it says "Home"."""
    args = [NewsletterFactory().pk] if name.startswith("newsletter_") else []
    page = read(client, reverse(name, args=args))

    steps = page.select("[data-w-breadcrumbs] li")
    assert steps[-1].get_text(strip=True) == title
    # The way there is in the header. A second title in the page would say it twice.
    assert [h1.get_text(strip=True) for h1 in page.select("h1")].count(title) <= 1


def test_the_maintenance_page_names_the_cache(client, settings):
    page = read(client, reverse("maintenance_admin"))

    backend = settings.CACHES["default"]["BACKEND"].rpartition(".")[2]
    assert page.select_one(".maintenance-dl dd").get_text(strip=True) == backend
