"""A digest leaves at most once, also when a run is slow or interrupted."""

from collections import Counter
from unittest.mock import patch

import pytest
from django.core.mail.backends.locmem import EmailBackend

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification
from apps.notifications.tasks import send_daily_digest, send_weekly_digest

pytestmark = pytest.mark.django_db

DIGESTS = {"daily": send_daily_digest, "weekly": send_weekly_digest}


@pytest.fixture(autouse=True)
def english(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"


class Killed(BaseException):
    """What the end of the worker looks like: no ``except Exception`` runs."""


@pytest.fixture(params=DIGESTS)
def digest(request):
    """The job of a digest and three members who wait for two notifications each."""
    members = ClubUserFactory.create_batch(3, digest_frequency=request.param)
    for title in ("Winter ride", "New rules"):
        create_notification(
            "news_published", title, "Body", recipients=members, channels=["email"]
        )
    return DIGESTS[request.param], members


def _addresses(mailoutbox):
    return Counter(email.to[0] for email in mailoutbox)


def _once(members):
    return Counter(member.email for member in members)


def _statuses(member):
    return set(member.notifications.values_list("status", flat=True))


def _fail_after_delivery(number, error):
    """A mail server that takes the email ``number`` and then raises."""
    send = EmailBackend.send_messages
    calls = iter(range(1, 100))

    def send_messages(self, messages):
        send(self, messages)
        if next(calls) == number:
            raise error

    return patch.object(EmailBackend, "send_messages", send_messages)


def test_an_interrupted_run_does_not_write_twice(digest, mailoutbox):
    send, members = digest

    with _fail_after_delivery(2, Killed()), pytest.raises(Killed):
        send()
    assert len(mailoutbox) == 2

    send()

    assert _addresses(mailoutbox) == _once(members)


def test_a_slow_run_leaves_the_rest_to_a_new_task(digest, settings, mailoutbox):
    send, members = digest
    late = settings.Q_CLUSTER["timeout"] - 1

    with (
        patch("apps.notifications.tasks.monotonic", side_effect=[0, 0, 0, late]),
        patch("apps.notifications.tasks.async_task") as new_task,
    ):
        send()

    assert len(mailoutbox) == 2
    new_task.assert_called_once_with(
        f"apps.notifications.tasks.{send.__name__}", [members[2].pk]
    )
    # A notification of this moment waits for the next digest.
    create_notification(
        "news_published", "Late", "Body", recipients=members[:1], channels=["email"]
    )

    send(*new_task.call_args.args[1:])

    assert _addresses(mailoutbox) == _once(members)
    assert _statuses(members[0]) == {"sent", "pending"}


def test_without_mail_server_the_worker_tries_again(digest, mailoutbox):
    send, members = digest

    # The worker repeats a job that raises.
    with patch.object(EmailBackend, "open", side_effect=ConnectionRefusedError):
        with pytest.raises(ConnectionRefusedError):
            send()
    assert set(NotificationQueue.objects.values_list("status", flat=True)) == {"pending"}

    send()

    assert _addresses(mailoutbox) == _once(members)


def test_a_refused_digest_does_not_stop_the_others(digest, mailoutbox):
    send, members = digest

    with _fail_after_delivery(1, OSError("refused")):
        send()
    send()

    assert _addresses(mailoutbox) == _once(members)
    assert sorted(_statuses(member).pop() for member in members) == [
        "failed",
        "sent",
        "sent",
    ]
    failed = NotificationQueue.objects.filter(status="failed")
    assert set(failed.values_list("error_message", "sent_at")) == {("refused", None)}


@pytest.mark.parametrize("url", ["", "https://club.example/en/news/"])
def test_a_long_text_is_cut_only_if_a_link_opens_the_rest(mailoutbox, url):
    member = ClubUserFactory(digest_frequency="daily")
    text = "First line.\n" + "word " * 45 + "The last day is Monday."
    create_notification(
        "news_published", "Long", text, url=url, recipients=[member], channels=["email"]
    )

    send_daily_digest()

    html = mailoutbox[0].alternatives[0].content
    assert ("The last day is Monday." in html) is (not url)
    assert ("First line.<br>" in html) is (not url)
    assert ("View details" in html) is bool(url)


def test_members_who_cannot_get_it_are_left_out(digest, mailoutbox):
    send, (inactive, without_address, member) = digest
    inactive.is_active = False
    inactive.save()
    without_address.email = ""
    without_address.save()

    send()

    assert _addresses(mailoutbox) == _once([member])
