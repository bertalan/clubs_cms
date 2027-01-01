"""The answer to a registration or a payment does not wait for the digest of the news."""

import pytest
from django.utils import timezone

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification
from apps.notifications.tasks import process_notification_queue

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.parametrize(
        "kind",
        ["event_registered", "payment_confirmed", "payment_instructions", "waitlist_promoted"],
    ),
]


def queue(user, kind):
    return create_notification(kind, "Title", "Body", recipients=[user], channels=["email"])


@pytest.mark.parametrize("frequency", ["immediate", "daily", "weekly"])
def test_it_leaves_at_once(kind, frequency, mailoutbox):
    [notice] = queue(ClubUserFactory(digest_frequency=frequency), kind)

    assert notice.scheduled_for is None
    process_notification_queue()

    assert [mail.subject for mail in mailoutbox] == ["Title"]


@pytest.mark.parametrize("choice", ["email_notifications", "event_updates"])
def test_who_does_not_want_these_emails_gets_none(kind, choice):
    assert queue(ClubUserFactory(**{choice: False}), kind) == []


def test_the_daily_limit_does_not_hold_it_back(kind, mailoutbox):
    person = ClubUserFactory()
    for _number in range(5):
        NotificationQueue.objects.create(
            recipient=person,
            notification_type="news_published",
            channel="email",
            status="sent",
            sent_at=timezone.now(),
        )
    [notice] = queue(person, kind)

    process_notification_queue()

    notice.refresh_from_db()
    assert notice.status == "sent"


def test_it_can_still_be_switched_off_from_the_email(kind, mailoutbox):
    queue(ClubUserFactory(), kind)

    process_notification_queue()

    assert "List-Unsubscribe" in mailoutbox[0].extra_headers
