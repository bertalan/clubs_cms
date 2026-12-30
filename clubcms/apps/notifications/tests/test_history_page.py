from datetime import timedelta

import pytest
from django.utils import timezone, translation
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue, NotificationsPage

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
