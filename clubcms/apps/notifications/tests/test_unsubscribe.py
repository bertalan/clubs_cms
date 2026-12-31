"""The link of the emails turns off one type of notification, without signing in."""

import pytest
from django.test import Client
from django.urls import reverse
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory
from apps.notifications.models import (
    NOTIFICATION_PREFERENCE_MAP,
    NOTIFICATION_TYPE_CHOICES,
    STAFF_TASK,
    UnsubscribeToken,
)
from apps.notifications.services import (
    check_user_preference,
    create_notification,
    generate_unsubscribe_token,
    send_email_notification,
    verify_unsubscribe_token,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("kind", set(dict(NOTIFICATION_TYPE_CHOICES)) - {STAFF_TASK})
def test_the_link_turns_off_every_type(client, kind):
    member = ClubUserFactory(partner_updates=True)
    assert check_user_preference(member, kind, "email")
    url = reverse("notifications:unsubscribe", args=[generate_unsubscribe_token(member, kind)])

    client.post(url)

    member.refresh_from_db()
    assert not check_user_preference(member, kind, "email")
    assert check_user_preference(ClubUserFactory(partner_updates=True), kind, "email")
    assert create_notification(kind, "Title", "Body", recipients=[member]) == []


def test_a_type_with_a_preference_can_be_turned_on_again(client):
    member = ClubUserFactory()
    token = generate_unsubscribe_token(member, "news_published")
    url = reverse("notifications:unsubscribe", args=[token])

    page = client.get(url).content.decode()
    assert "News published" in page and "news_updates" not in page
    assert "account settings" in page
    response = client.post(url)

    done = response.content.decode()
    assert "Successfully unsubscribed" in done and "account settings" in done
    member.refresh_from_db()
    assert not member.news_updates
    member.news_updates = True
    assert check_user_preference(member, "news_published", "email")


def test_a_type_without_a_preference_does_not_promise_a_setting(client):
    kind = "photo_position"
    assert kind not in NOTIFICATION_PREFERENCE_MAP
    member = ClubUserFactory()
    token = generate_unsubscribe_token(member, kind)
    url = reverse("notifications:unsubscribe", args=[token])

    page = client.get(url).content.decode()
    assert "Place of your photos" in page
    assert "account settings" not in page
    response = client.post(url)

    done = response.content.decode()
    assert response.status_code == 200
    assert "Successfully unsubscribed" in done
    assert "account settings" not in done
    # The link of a later email is the same and does not subscribe again.
    assert generate_unsubscribe_token(member, kind) == token
    assert UnsubscribeToken.objects.get(token=token).unsubscribed_at
    assert check_user_preference(member, "news_published", "email")


@pytest.fixture
def one_click(settings, mailoutbox):
    """The address that a mail program finds in the headers of an email."""
    settings.WAGTAILADMIN_BASE_URL = ""

    def send(language="en"):
        member = ClubUserFactory()
        UserProfile.objects.create(user=member, preferred_language=language)
        (notification,) = create_notification(
            "news_published", "Ride", "Body", recipients=[member], channels=["email"]
        )
        send_email_notification(notification)
        headers = mailoutbox[-1].extra_headers
        assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
        return member, headers["List-Unsubscribe"].strip("<>")

    return send


@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_one_click_of_a_mail_program(one_click, language):
    """RFC 8058: a POST without cookies and CSRF token, and no redirect."""
    member, url = one_click(language)

    response = Client(enforce_csrf_checks=True).post(
        url, {"List-Unsubscribe": "One-Click"}
    )

    assert response.status_code == 200
    member.refresh_from_db()
    assert not member.news_updates
    assert member.email_notifications and member.event_updates


def test_opening_the_link_changes_nothing(one_click):
    """Mail scanners open every link."""
    member, url = one_click("it")

    # The page opens for a reader whose browser has another language too.
    response = Client().get(url, headers={"accept-language": "de"})

    assert "Conferma" in response.content.decode()
    member.refresh_from_db()
    assert member.news_updates
    assert not UnsubscribeToken.objects.exclude(unsubscribed_at=None).exists()


@pytest.mark.parametrize("kind", ["news_published", "photo_position"])
def test_the_links_of_earlier_emails_work_after_a_new_key(client, settings, kind):
    """The table has one token for each person and type, and the next email changes it."""
    member, other = ClubUserFactory(), ClubUserFactory()
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "the oldest key", []
    oldest = generate_unsubscribe_token(member, kind)
    settings.SECRET_KEY = "the key of before"
    before = generate_unsubscribe_token(member, kind)
    settings.SECRET_KEY = "the new key"
    settings.SECRET_KEY_FALLBACKS = ["the key of before", "the oldest key"]
    new = generate_unsubscribe_token(member, kind)
    generate_unsubscribe_token(other, kind)
    generate_unsubscribe_token(member, "event_published")

    assert len({oldest, before, new}) == 3
    for token in (oldest, before, new):
        assert verify_unsubscribe_token(token) == (member, kind)

    response = client.post(reverse("notifications:unsubscribe", args=[oldest]))

    assert "Successfully unsubscribed" in response.content.decode()
    member.refresh_from_db()
    assert not check_user_preference(member, kind, "email")
    assert check_user_preference(member, "event_published", "email")
    assert check_user_preference(other, kind, "email")


def test_a_key_that_is_not_in_the_list_any_more_makes_no_links(settings):
    member = ClubUserFactory()
    settings.SECRET_KEY = "a stolen key"
    stolen = generate_unsubscribe_token(member, "news_published")
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "the new key", ["the key of before"]
    generate_unsubscribe_token(member, "news_published")

    assert verify_unsubscribe_token(stolen) is None
    assert verify_unsubscribe_token("é" * 64) is None


def test_only_an_earlier_key_makes_the_search_long(settings, django_assert_num_queries):
    member = ClubUserFactory()
    token = generate_unsubscribe_token(member, "news_published")
    settings.SECRET_KEY_FALLBACKS = []
    with django_assert_num_queries(1):
        assert verify_unsubscribe_token("0" * 64) is None

    settings.SECRET_KEY_FALLBACKS = ["the key of before"]
    with django_assert_num_queries(1):
        assert verify_unsubscribe_token(token) == (member, "news_published")
    with django_assert_num_queries(1):
        assert verify_unsubscribe_token("success") is None


def test_a_wrong_token_changes_nothing(one_click):
    member, url = one_click()
    token = url.strip("/").split("/")[-1]
    assert len(token) == 64

    for wrong in ("0" * 64, token[:-1] + ("0" if token[-1] != "0" else "1"), "success"):
        response = Client(enforce_csrf_checks=True).post(url.replace(token, wrong))
        assert "Invalid link" in response.content.decode()

    member.refresh_from_db()
    assert member.news_updates
