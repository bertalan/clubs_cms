"""
Decisions that wait for the staff: about registrations, and about accounts to delete.

A notice counts only if somebody gets it. As long as nobody does, an hourly job tries again:
``apps.events.tasks`` and ``apps.members.deletion``.
"""

import logging

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType

from apps.notifications import services
from apps.notifications.models import STAFF_TASK, NotificationQueue

logger = logging.getLogger(__name__)

PERMISSION = "events.change_eventregistration"


def who_decides(permission=PERMISSION):
    """Who can open the pages of the decisions, and has an address to write to."""
    people = (
        get_user_model()
        .objects.with_perm(permission, backend="django.contrib.auth.backends.ModelBackend")
        .exclude(email="")
        .select_related("wagtail_userprofile")
    )
    return [person for person in people if person.has_perm("wagtailadmin.access_admin")]


def tell_staff(item, title, body, url, *, permission=PERMISSION, since=None):
    """
    Queue one notice about *item* for each person who can decide.

    Nothing new if one was sent, after *since*, or is about to leave. Returns whether
    somebody knows.
    """
    notices = NotificationQueue.objects.filter(
        notification_type=STAFF_TASK,
        content_type=ContentType.objects.get_for_model(item),
        object_id=str(item.pk),
    )
    if since:
        notices = notices.filter(created_at__gte=since)
    if notices.exclude(status__in=["failed", "skipped"]).exists():
        return True

    if services.create_notification(
        notification_type=STAFF_TASK,
        title=title,
        body=body,
        url=url,
        recipients=who_decides(permission),
        channels=["email"],
        content_object=item,
    ):
        return True
    logger.error(
        "Nobody can be told that %s %s waits for a decision: no active user with an "
        "email address has the permission %s. The site tries again in an hour.",
        item._meta.label,
        item.pk,
        permission,
    )
    return False
