"""The button of a notification email opens the page."""

import re

import pytest

from apps.factories import ClubUserFactory
from apps.notifications.services import (
    build_digest_html,
    build_email_html,
    create_notification,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "url, link",
    [
        ("/events/winter-ride/", "https://club.example/events/winter-ride/"),
        # News and gallery notices pass the full address
        ("https://club.example/en/news/ride/", "https://club.example/en/news/ride/"),
    ],
)
def test_the_link_has_the_address_of_the_site_once(settings, url, link):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    member = ClubUserFactory()
    (notification,) = create_notification(
        "news_published", "Ride", "Body", url, [member], ["email"]
    )

    for html in (build_email_html(notification), build_digest_html(member, [notification])):
        assert link in re.findall(r'href="([^"]+)"', html)


def test_the_unsubscribe_link_opens_its_page(client, settings):
    settings.WAGTAILADMIN_BASE_URL = ""
    (notification,) = create_notification(
        "news_published", "Ride", "Body", "", [ClubUserFactory()], ["email"]
    )
    (path,) = re.findall(r'href="(/notifications/[^"]+)"', build_email_html(notification))

    response = client.get(path, follow=True)

    assert response.status_code == 200
    assert "Confirm unsubscribe" in response.content.decode()
