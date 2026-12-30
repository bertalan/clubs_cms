"""A task for staff is work: no personal choice about notifications stops or delays it."""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification, generate_unsubscribe_token
from apps.notifications.tasks import process_notification_queue, send_weekly_digest

pytestmark = pytest.mark.django_db


def queue(user, kind="staff_task"):
    created = create_notification(
        kind, "Title", "Body", url="/admin/", recipients=[user], channels=["email"]
    )
    return created[0] if created else None


def status(notice):
    notice.refresh_from_db()
    return notice.status


@pytest.mark.parametrize(
    "choices",
    [
        {"email_notifications": False},
        {"event_updates": False},
        {"digest_frequency": "daily"},
        {"digest_frequency": "weekly"},
    ],
    ids=["no emails", "no events", "daily", "weekly"],
)
def test_it_leaves_at_once_whatever_the_person_chose(choices, mailoutbox):
    notice = queue(ClubUserFactory(**choices))

    assert notice.scheduled_for is None
    send_weekly_digest()
    assert status(notice) == "pending"
    process_notification_queue()

    assert status(notice) == "sent"
    assert len(mailoutbox) == 1


def test_the_unsubscribe_link_does_not_stop_it(client, mailoutbox):
    person = ClubUserFactory()
    token = generate_unsubscribe_token(person, "staff_task")
    client.post(reverse("notifications:unsubscribe", args=[token]))

    assert queue(person)


def test_the_email_offers_no_way_to_unsubscribe(mailoutbox):
    queue(ClubUserFactory())

    process_notification_queue()

    [mail] = mailoutbox
    assert "List-Unsubscribe" not in mail.extra_headers
    assert "nsubscribe" not in mail.alternatives[0].content


def test_the_daily_limit_of_emails_does_not_count_for_tasks(mailoutbox):
    many_news, many_tasks = ClubUserFactory.create_batch(2, digest_frequency="immediate")
    for person, kind in [(many_news, "news_published"), (many_tasks, "staff_task")]:
        for _number in range(5):
            NotificationQueue.objects.create(
                recipient=person,
                notification_type=kind,
                channel="email",
                status="sent",
                sent_at=timezone.now(),
            )
    task, news = queue(many_news), queue(many_news, "news_published")
    # The tasks do not use up the emails that the person asked for.
    wanted = queue(many_tasks, "news_published")

    process_notification_queue()

    assert (status(task), status(news), status(wanted)) == ("sent", "skipped", "sent")
