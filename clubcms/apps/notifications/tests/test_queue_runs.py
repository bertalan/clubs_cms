"""Two runs of the queue at the same time, and a run that was killed."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.mail.backends.locmem import EmailBackend
from django.utils import timezone

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue, PushSubscription
from apps.notifications.tasks import process_notification_queue

pytestmark = pytest.mark.django_db


class Killed(BaseException):
    """What the end of the worker looks like: no ``except Exception`` runs."""


@pytest.fixture
def entry():
    return NotificationQueue.objects.create(
        notification_type="news_published",
        recipient=ClubUserFactory(digest_frequency="immediate"),
        channel="email",
        title="Winter ride",
        body="See you on Sunday.",
    )


def _status(entry):
    entry.refresh_from_db()
    return entry.status


def _after(**time):
    return patch(
        "django.utils.timezone.now", return_value=timezone.now() + timedelta(**time)
    )


def _run_that_is_killed():
    with (
        patch.object(EmailBackend, "send_messages", side_effect=Killed),
        pytest.raises(Killed),
    ):
        process_notification_queue()


def test_two_runs_send_an_email_once(entry, mailoutbox):
    send = EmailBackend.send_messages
    second_run = iter([process_notification_queue])

    def send_messages(self, messages):
        for run in second_run:
            run()
        return send(self, messages)

    with patch.object(EmailBackend, "send_messages", send_messages):
        process_notification_queue()

    assert len(mailoutbox) == 1
    assert _status(entry) == "sent"


def test_two_runs_send_a_push_once(entry, settings):
    settings.WEBPUSH_SETTINGS = {"VAPID_PRIVATE_KEY": "x", "VAPID_ADMIN_EMAIL": "a@b.c"}
    NotificationQueue.objects.update(channel="push")
    PushSubscription.objects.create(
        user=entry.recipient, endpoint="https://push.example.com/1"
    )
    second_run = iter([process_notification_queue])

    def push(**kwargs):
        for run in second_run:
            run()

    with patch("pywebpush.webpush", side_effect=push) as webpush:
        process_notification_queue()

    assert webpush.call_count == 1
    assert _status(entry) == "sent"


def test_a_run_skips_a_row_that_another_run_took_after_the_list(entry, mailoutbox):
    second = NotificationQueue.objects.create(
        notification_type="news_published",
        recipient=ClubUserFactory(digest_frequency="immediate"),
        channel="email",
        title="Summer ride",
        body="See you in June.",
    )
    send = EmailBackend.send_messages

    def send_messages(self, messages):
        NotificationQueue.objects.filter(pk=second.pk).update(
            status="sending", claimed_at=timezone.now()
        )
        return send(self, messages)

    with patch.object(EmailBackend, "send_messages", send_messages):
        process_notification_queue()

    assert [email.subject for email in mailoutbox] == ["Winter ride"]
    assert _status(second) == "sending"


def test_a_row_of_a_killed_run_is_sent_later(entry, mailoutbox):
    _run_that_is_killed()
    assert _status(entry) == "sending"

    # The other run could still be working.
    process_notification_queue()
    assert mailoutbox == []

    with _after(minutes=5):
        process_notification_queue()
        process_notification_queue()

    assert _status(entry) == "sent"
    assert len(mailoutbox) == 1


def test_a_row_that_stops_two_runs_is_given_up(entry, mailoutbox, caplog):
    _run_that_is_killed()
    with _after(minutes=5):
        _run_that_is_killed()

    with _after(minutes=10):
        process_notification_queue()

    assert _status(entry) == "failed"
    assert entry.error_message
    assert mailoutbox == []
    assert "1 given up" in caplog.text


def test_a_row_of_a_run_killed_days_ago_is_too_old(entry, mailoutbox):
    _run_that_is_killed()

    with _after(hours=49):
        process_notification_queue()

    assert _status(entry) == "skipped"
    assert mailoutbox == []
