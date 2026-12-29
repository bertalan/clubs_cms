from datetime import timedelta

import pytest
from django.utils import timezone, translation
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue, NotificationsPage

pytestmark = pytest.mark.django_db


def test_elapsed_time_is_one_translatable_sentence(rf, add_translations):
    add_translations("fr", {"%(time)s ago": "il y a %(time)s"})
    page = Page.objects.get(depth=2).add_child(
        instance=NotificationsPage(title="Notifications", slug="notifications-x")
    )
    user = ClubUserFactory()
    NotificationQueue.objects.create(
        notification_type="news_published",
        recipient=user,
        channel="in_app",
        status="sent",
        sent_at=timezone.now() - timedelta(hours=3, minutes=1),
        title="Winter ride",
        body="See you on Sunday.",
    )
    request = rf.get("/")
    request.user = user

    with translation.override("fr"):
        content = page.serve(request).render().content.decode()

    text = " ".join(content.replace("\xa0", " ").split())
    assert "> il y a 3 heures, 1 minute </time>" in text
