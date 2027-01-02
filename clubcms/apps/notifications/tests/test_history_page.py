from datetime import timedelta

import pytest
from django.utils import timezone, translation
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue, NotificationsPage
from apps.notifications.services import create_notification

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "language, three_days",
    [
        ("en", "3 days ago"),
        ("it", "3 giorni fa"),
        # "vor" needs the dative ("vor 3 Tagen"), which timesince does not give.
        ("de", "3 Tage her"),
        ("fr", "il y a 3 jours"),
        ("es", "hace 3 días"),
    ],
)
def test_elapsed_time_is_a_correct_sentence_in_every_language(rf, language, three_days):
    page = Page.objects.get(depth=2).add_child(
        instance=NotificationsPage(title="Notifications", slug="notifications-x")
    )
    user = ClubUserFactory()
    NotificationQueue.objects.create(
        notification_type="news_published",
        recipient=user,
        channel="in_app",
        status="sent",
        sent_at=timezone.now() - timedelta(days=3, seconds=30),
        title="Winter ride",
        body="See you on Sunday.",
    )
    request = rf.get("/")
    request.user = user

    with translation.override(language):
        content = page.serve(request).render().content.decode()

    text = " ".join(content.replace("\xa0", " ").split())
    assert f"> {three_days} </time>" in text


def test_a_long_text_is_shown_to_its_end(rf):
    page = Page.objects.get(depth=2).add_child(
        instance=NotificationsPage(title="Notifications", slug="notifications-x")
    )
    request = rf.get("/")
    request.user = ClubUserFactory()
    NotificationQueue.objects.create(
        notification_type="photo_position",
        recipient=request.user,
        channel="in_app",
        status="sent",
        sent_at=timezone.now(),
        title="Place of your photos",
        body="word " * 60 + "If you do not answer by 30 March, it is deleted.",
    )

    content = page.serve(request).render().content.decode()

    assert "If you do not answer by 30 March, it is deleted." in content


BOTH = ["Email", "Push notification"]


@pytest.fixture
def history(rf):
    """The notices on the page of a member, as (title, channels), and the HTML."""
    page = Page.objects.get(depth=2).add_child(
        instance=NotificationsPage(title="Notifications", slug="notifications-x")
    )

    def read(user):
        request = rf.get("/")
        request.user = user
        response = page.serve(request).render()
        notices = response.context_data["notifications"]
        return [
            (notice.title, [str(name) for _, name in notice.channel_names]) for notice in notices
        ], response.content.decode()

    return read


def _send(user, title="Ride", channels=("email", "push"), ago=timedelta(0), **fields):
    """A notice that has left by all its channels, ``ago`` from now."""
    notices = create_notification("news_published", title, "Body", "/ride/", [user], channels)
    made = timezone.now() - ago
    for number, notice in enumerate(notices):
        # As in the queue: the rows are made one after the other, and leave in any order.
        times = {"created_at": made + timedelta(microseconds=number * 50)}
        times["sent_at"] = made + timedelta(minutes=5 - number)
        NotificationQueue.objects.filter(pk=notice.pk).update(
            status="sent", **{**times, **fields}
        )
    return notices


@pytest.fixture
def reader():
    return ClubUserFactory(push_notifications=True)


def test_a_notice_by_email_and_push_is_there_once(reader, history):
    _send(reader)

    notices, html = history(reader)

    assert notices == [("Ride", BOTH)]
    assert html.count("<h2") == 1
    assert html.count("page-notification-history__channel-badge") == 2
    assert NotificationQueue.objects.filter(recipient=reader).count() == 2


def test_the_email_of_a_digest_is_the_same_notice(reader, history):
    """The push leaves at once, the email some days later: the time is the first one."""
    _, push = _send(reader, "First", ago=timedelta(days=6))
    _send(reader, "Second", ago=timedelta(days=3))
    NotificationQueue.objects.filter(title="First", channel="email").update(sent_at=timezone.now())

    notices, _ = history(reader)

    assert notices == [("Second", BOTH), ("First", BOTH)]


def test_only_the_channels_that_left_are_there(reader, history):
    _, push = _send(reader)
    NotificationQueue.objects.filter(pk=push.pk).update(status="skipped", sent_at=None)

    assert history(reader)[0] == [("Ride", ["Email"])]


def test_two_notices_with_the_same_words_stay_two(reader, history):
    _send(reader, ago=timedelta(days=2))
    _send(reader)
    _send(reader, channels=["email"], ago=timedelta(hours=1))

    assert [channels for _, channels in history(reader)[0]] == [
        BOTH, ["Email"], BOTH
    ]


def test_the_notices_of_another_member_do_not_count(reader, history):
    other = ClubUserFactory(push_notifications=True)
    _send(reader, channels=["email"])
    _send(other, channels=["push"])

    assert history(reader)[0] == [("Ride", ["Email"])]


def test_a_page_has_as_many_notices_as_before(reader, history):
    for number in range(27):
        _send(reader, f"Ride {number}", ago=timedelta(hours=number))

    notices, html = history(reader)

    assert [title for title, _ in notices] == [f"Ride {number}" for number in range(25)]
    assert "Page 1 of 2" in html
