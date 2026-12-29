"""A worker that starts after a long stop must not send the backlog."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from apps.core.schedules import sync_schedules
from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue
from apps.notifications.tasks import (
    process_notification_queue,
    send_daily_digest,
    send_weekly_digest,
)

pytestmark = pytest.mark.django_db

DIGESTS = {"daily": send_daily_digest, "weekly": send_weekly_digest}


@pytest.fixture
def queue():
    def _queue(hours_old=0, frequency="immediate", scheduled_for=None, **fields):
        user = ClubUserFactory(digest_frequency=frequency)
        entry = NotificationQueue.objects.create(
            **{
                "notification_type": "news_published",
                "recipient": user,
                "channel": "email",
                "title": "Winter ride",
                "body": "See you on Sunday.",
                "scheduled_for": scheduled_for,
                **fields,
            }
        )
        # auto_now_add ignores a value given to create()
        NotificationQueue.objects.filter(pk=entry.pk).update(
            created_at=timezone.now() - timedelta(hours=hours_old)
        )
        return entry

    return _queue


def _status(entry):
    entry.refresh_from_db()
    return entry.status


def test_the_queue_skips_old_notifications_and_sends_the_others(queue, mailoutbox):
    old = [queue(49), queue(24 * 300, channel="push")]
    recent = queue(47)

    process_notification_queue()

    assert [_status(entry) for entry in old] == ["skipped", "skipped"]
    assert old[0].error_message
    assert _status(recent) == "sent"
    assert [email.to for email in mailoutbox] == [[recent.recipient.email]]


def test_the_club_chooses_the_limit(queue, settings, mailoutbox):
    settings.NOTIFICATION_MAX_AGE_HOURS = 6
    entry = queue(7)

    process_notification_queue()

    assert _status(entry) == "skipped"
    assert mailoutbox == []


def test_a_postponed_notification_ages_from_its_date(queue, mailoutbox):
    now = timezone.now()
    due = queue(24 * 10, scheduled_for=now - timedelta(hours=1))
    late = queue(24 * 10, scheduled_for=now - timedelta(hours=49))
    future = queue(24 * 10, scheduled_for=now + timedelta(days=1))

    process_notification_queue()

    assert [_status(e) for e in (due, late, future)] == ["sent", "skipped", "pending"]
    assert len(mailoutbox) == 1


@pytest.mark.parametrize("frequency", DIGESTS)
def test_a_digest_leaves_out_old_notifications(frequency, queue, mailoutbox):
    old = queue(49, frequency)
    # Created six days ago, for the digest of today
    waiting = queue(24 * 6, frequency, timezone.now() + timedelta(hours=1))

    DIGESTS[frequency]()

    assert _status(old) == "skipped"
    assert _status(waiting) == "sent"
    assert [email.to for email in mailoutbox] == [[waiting.recipient.email]]


@pytest.mark.parametrize("frequency", DIGESTS)
def test_the_queue_leaves_the_emails_of_a_digest_to_the_digest(
    frequency, queue, mailoutbox
):
    entry = queue(1, frequency, timezone.now() - timedelta(minutes=1))

    process_notification_queue()

    assert _status(entry) == "pending"
    assert mailoutbox == []


def test_migrate_closes_the_backlog_before_it_schedules_the_queue(queue):
    """During a deploy the worker can still run the code without the age limit."""
    old, recent = queue(49), queue(1)

    sync_schedules()

    assert _status(old) == "skipped"
    assert _status(recent) == "pending"


def test_the_queue_stops_before_the_worker_kills_it(queue, settings, mailoutbox):
    entries = [queue(2), queue(1)]
    clock = iter([0, 0, settings.Q_CLUSTER["timeout"] - 1])

    with patch("apps.notifications.tasks.monotonic", side_effect=clock):
        process_notification_queue()

    assert [_status(entry) for entry in entries] == ["sent", "pending"]
