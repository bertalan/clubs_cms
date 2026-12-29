"""The link of the emails turns off one type of notification, without signing in."""

import pytest
from django.urls import reverse

from apps.factories import ClubUserFactory
from apps.notifications.models import (
    NOTIFICATION_PREFERENCE_MAP,
    NOTIFICATION_TYPE_CHOICES,
    UnsubscribeToken,
)
from apps.notifications.services import (
    check_user_preference,
    create_notification,
    generate_unsubscribe_token,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("kind", dict(NOTIFICATION_TYPE_CHOICES))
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

    assert response.url == reverse("notifications:unsubscribe_success")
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
