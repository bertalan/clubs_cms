"""
Every address in an email is complete, with the domain of the site from the settings.

An email has no page to start from: "/en/news/" opens nothing in it.
"""

import json
import re
from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone
from wagtail.documents import get_document_model
from wagtail.models import Page, Site

from apps.core.email_links import complete_address
from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_ask_for_help import request_data, worker_emails
from apps.notifications.models import NotificationQueue, NotificationsPage
from apps.notifications.services import create_notification, send_email_notification
from apps.notifications.tasks import send_daily_digest
from apps.website.models import NewsIndexPage, NewsPage, SentNewsletter
from apps.website.services_newsletter import send_newsletter, send_scheduled_newsletters

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

SITE = "https://club.example"
ELSEWHERE = "another-name.example"


@pytest.fixture(autouse=True, params=["", "/"], ids=["", "slash"])
def address_of_the_site(request, settings):
    """Some clubs write the address with a slash at the end."""
    settings.WAGTAILADMIN_BASE_URL = SITE + request.param
    settings.MEMBER_EMAIL_LANGUAGE = "en"


@pytest.fixture
def home():
    return Page.objects.get(depth=2)


@pytest.fixture
def second_site(home):
    """With two sites Wagtail already gives the whole address of a page."""
    other = home.get_parent().add_child(instance=Page(title="Other", slug="other"))
    Site.objects.create(hostname="other.example", root_page=other)
    main = Site.objects.get(is_default_site=True)
    main.hostname, main.port = "club.example", 443
    main.save()


def addresses_in(email):
    """All the links and the images of the HTML."""
    [(html, _type)] = email.alternatives
    return re.findall(r'\s(?:href|src)="([^"]*)"', html)


def assert_complete(addresses):
    assert addresses
    complete = re.compile(r"https?://[\w.-]+/(?!/)|mailto:")
    assert [one for one in addresses if not complete.match(one) or "://" in one[8:]] == []


# ---------------------------------------------------------------------------
# One address
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written, complete",
    [
        ("/en/news/", f"{SITE}/en/news/"),
        ("//files.example/a.pdf", "https://files.example/a.pdf"),
        ("https://files.example/a.pdf", "https://files.example/a.pdf"),
        ("mailto:club@club.example", "mailto:club@club.example"),
        ("tel:+39333", "tel:+39333"),
        ("#rules", "#rules"),
        ("", ""),
    ],
)
def test_only_an_address_without_a_domain_changes(written, complete):
    assert complete_address(written) == complete


# ---------------------------------------------------------------------------
# The newsletter
# ---------------------------------------------------------------------------


@pytest.fixture
def letter(home):
    """The body of a newsletter with every kind of link, and the addresses it must have."""
    page = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    document = get_document_model().objects.create(
        title="Rules", file=ContentFile(b"rules", name="rules.pdf")
    )
    text = (
        f'<p>Read <a linktype="page" id="{page.pk}">the news</a>.</p>'
        f'<p>Here are <a linktype="document" id="{document.pk}">the rules</a>.</p>'
        '<p>See <a href="/en/events/?when=all&amp;year=2027">the rides</a>'
        ' and <a href="https://friends.example/">the friends</a>'
        ' or <a href="mailto:club@club.example">write to us</a>. Tea &amp; cake.</p>'
        '<p>https://club.example/en/</p>'
    )
    body = [
        {"type": "text", "value": text},
        {"type": "image", "value": {"image": ImageFactory().pk, "caption": "", "alt_text": "Us"}},
        {"type": "button", "value": {"text": "Sign up", "url": "/en/join/", "style": "primary"}},
    ]
    return json.dumps(body), {
        "the news": f"{SITE}{page.url}",
        "the rules": f"{SITE}{document.url}",
        "the rides": f"{SITE}/en/events/?when=all&year=2027",
        "the friends": "https://friends.example/",
        "write to us": "club@club.example",
        "Sign up": f"{SITE}/en/join/",
    }


def test_the_links_of_a_newsletter_are_complete(letter, mailoutbox):
    body, expected = letter
    NewsletterSubscriptionFactory()

    send_newsletter(NewsletterFactory(body=body).pk)

    [email] = mailoutbox
    addresses = [one.replace("&amp;", "&") for one in addresses_in(email)]
    assert_complete(addresses)
    del expected["write to us"]
    assert set(expected.values()) <= set(addresses)
    assert any(one.startswith(f"{SITE}/media/") for one in addresses)


def test_the_plain_text_of_a_newsletter_has_the_addresses_too(letter, mailoutbox):
    body, expected = letter
    NewsletterSubscriptionFactory()

    send_newsletter(NewsletterFactory(body=body).pk)

    text = mailoutbox[0].body
    button = expected.pop("Sign up")
    for words, address in expected.items():
        assert f"{words} ({address})" in text
    assert f"Sign up: {button}" in text
    # One paragraph per line, and the characters that a person reads.
    assert "Tea & cake.\nhttps://club.example/en/\n" in text


@pytest.mark.parametrize("status", ["scheduled", "sending"])
def test_a_newsletter_already_in_the_queue_leaves_with_complete_links(
    letter, mailoutbox, status
):
    body, expected = letter
    now = timezone.now()
    NewsletterSubscriptionFactory()
    newsletter = NewsletterFactory(body=body)
    SentNewsletter.objects.filter(pk=newsletter.pk).update(
        status=status,
        scheduled_at=now - timedelta(minutes=10),
        progress_at=now - timedelta(minutes=5),
    )

    send_scheduled_newsletters()

    [email] = mailoutbox
    assert_complete(addresses_in(email))
    assert expected["the news"] in addresses_in(email)


# ---------------------------------------------------------------------------
# The notifications
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sites", [1, 2])
def test_the_news_has_one_domain(home, request, mailoutbox, sites):
    if sites == 2:
        request.getfixturevalue("second_site")
    ClubUserFactory()
    NewsletterSubscriptionFactory()
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    intro = '<p>Read <a href="/en/events/">the rides</a></p>'
    page = index.add_child(
        instance=NewsPage(
            title="Ride",
            slug="ride",
            intro=intro,
            display_date=timezone.localdate(),
            send_newsletter=True,
            live=False,
        )
    )
    page.save_revision().publish()

    for notice in NotificationQueue.objects.filter(channel="email"):
        send_email_notification(notice)
    send_newsletter(SentNewsletter.objects.get().pk)

    path = "/en/news/ride/"
    assert len(mailoutbox) == 2
    for email in mailoutbox:
        assert_complete(addresses_in(email))
        assert f"{SITE}{path}" in addresses_in(email)


@pytest.mark.parametrize("sites", [1, 2])
def test_the_digest_has_one_domain(home, request, mailoutbox, sites):
    if sites == 2:
        request.getfixturevalue("second_site")
    home.add_child(instance=NotificationsPage(title="Notices", slug="notices"))
    member = ClubUserFactory(digest_frequency="daily")
    create_notification("news_published", "Ride", "Body", "/en/news/", [member], ["email"])
    NotificationQueue.objects.update(scheduled_for=timezone.now() - timedelta(minutes=1))

    send_daily_digest()

    [email] = mailoutbox
    assert_complete(addresses_in(email))
    assert {f"{SITE}/en/news/", f"{SITE}/en/notices/"} <= set(addresses_in(email))


# ---------------------------------------------------------------------------
# The emails that leave after a request
# ---------------------------------------------------------------------------


@pytest.fixture
def reached_by_another_name(settings):
    """The server answers also to other names, and the emails do not repeat them."""
    settings.ALLOWED_HOSTS = ["*"]
    return {"HTTP_HOST": ELSEWHERE}


def sign_up(client, email, **extra):
    data = {
        "username": "grace",
        "email": email,
        "password1": "a-long-Password-81",
        "password2": "a-long-Password-81",
        "first_name": "Grace",
        "last_name": "Bianchi",
        "is_adult": "on",
    }
    client.post(reverse("account_signup"), data, **extra)


def test_the_link_that_confirms_an_address(client, reached_by_another_name, mailoutbox):
    sign_up(client, "grace@example.com", **reached_by_another_name)

    [email] = mailoutbox
    assert ELSEWHERE not in email.body
    assert f"{SITE}/en/account/confirm-email/" in email.body


def test_the_email_to_who_has_an_account_already(client, reached_by_another_name, mailoutbox):
    ClubUserFactory(email="grace@example.com")

    sign_up(client, "grace@example.com", **reached_by_another_name)

    [email] = mailoutbox
    assert ELSEWHERE not in email.body
    assert f"{SITE}{reverse('account_reset_password')}" in email.body


def test_the_link_to_the_page_in_a_request_for_help(client, home, reached_by_another_name):
    page = home.add_child(instance=MutualAidPage(title="Mutual aid", slug="aid"))
    add_helpers(1)

    client.post(page.url + "ask/", request_data(), **reached_by_another_name)

    [email] = worker_emails()
    assert ELSEWHERE not in email.body
    assert f"{page.full_url}ask/" in email.body
