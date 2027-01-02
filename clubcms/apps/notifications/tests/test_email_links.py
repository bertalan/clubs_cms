"""The button of a notification email opens the page."""

import re

import pytest
from wagtail.models import Locale, Page

from apps.factories import ClubUserFactory
from apps.notifications.services import (
    build_digest_html,
    build_email_html,
    create_notification,
)
from apps.notifications.tasks import process_notification_queue, send_daily_digest
from apps.website.models import NewsIndexPage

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
    (path,) = re.findall(r'href="([^"]+/unsubscribe/[^"]+)"', build_email_html(notification))

    response = client.get(path)

    assert response.status_code == 200
    assert "Confirm unsubscribe" in response.content.decode()


def _text_and_html(email):
    return email.body, email.alternatives[0].content


@pytest.mark.parametrize(
    "url, link",
    [
        ("/events/winter-ride/", "https://club.example/events/winter-ride/"),
        ("https://club.example/en/news/ride/", "https://club.example/en/news/ride/"),
    ],
)
def test_the_text_of_a_notice_has_the_same_link_as_the_html(settings, mailoutbox, url, link):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    member = ClubUserFactory(digest_frequency="immediate")
    create_notification("news_published", "Ride", "We leave at 9.", url, [member], ["email"])

    process_notification_queue()

    text, html = _text_and_html(mailoutbox[0])
    assert text == f"We leave at 9.\n\n{link}"
    assert f'href="{link}"' in html


def test_the_text_of_a_digest_has_the_link_of_each_notice(settings, mailoutbox):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    member = ClubUserFactory(digest_frequency="daily")
    for title, url in (("Ride", "/events/ride/"), ("Rules", "")):
        create_notification("news_published", title, "Body", url, [member], ["email"])

    send_daily_digest()

    text, html = _text_and_html(mailoutbox[0])
    assert text == "- Rules: Body\n- Ride: Body\n  https://club.example/events/ride/"
    assert 'href="https://club.example/events/ride/"' in html


@pytest.mark.parametrize("frequency", ["immediate", "daily"])
def test_the_link_of_the_text_is_in_the_language_of_the_member(settings, mailoutbox, frequency):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    italian, _ = Locale.objects.get_or_create(language_code="it")
    home = Page.objects.get(depth=2)
    there = home.copy_for_translation(italian)
    there.save_revision().publish()
    there.add_child(instance=NewsIndexPage(title="Notizie", slug="notizie", locale=italian))
    member = ClubUserFactory(digest_frequency=frequency, email_language="it")
    create_notification("news_published", "Giro", "Testo", "/notizie/", [member], ["email"])

    process_notification_queue()
    send_daily_digest()

    (email,) = mailoutbox
    text, html = _text_and_html(email)
    assert text.endswith("https://club.example/it/notizie/")
    assert 'href="https://club.example/it/notizie/"' in html


def test_a_notice_without_a_page_has_only_its_text(mailoutbox):
    member = ClubUserFactory(digest_frequency="immediate")
    create_notification("news_published", "Ride", "Body", "", [member], ["email"])

    process_notification_queue()

    assert mailoutbox[0].body == "Body"
