"""
The places where photos were taken, when the author has to confirm them.

Photos sent before members could choose carried their position in the file.
``clean_photo_uploads`` moves it to the database, where it waits for the answer
of the author until ``PhotoUpload.position_confirm_by``.
"""

import logging

from django.contrib.auth import get_user_model
from django.db.models import Min, Q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification, send_email_notification
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

logger = logging.getLogger(__name__)

NOTICE = "photo_position"


def delete_expired_positions():
    """Daily job: delete the positions that nobody confirmed in time."""
    expired = PhotoUpload.objects.filter(position_confirm_by__lt=timezone.localdate())
    count = expired.update(latitude=None, longitude=None, position_confirm_by=None)
    logger.info("Deleted %s photo positions that were not confirmed", count)


def authors_to_ask(upload_ids=()):
    """
    Active authors with a position to confirm who have not received the notice.

    ``upload_ids`` adds uploads whose position is not in the database yet.
    """
    waiting = PhotoUpload.objects.filter(
        Q(position_confirm_by__gte=timezone.localdate()) | Q(pk__in=upload_ids)
    )
    told = NotificationQueue.objects.filter(notification_type=NOTICE)
    return (
        get_user_model()
        .objects.filter(is_active=True, pk__in=waiting.values("uploaded_by"))
        .exclude(pk__in=told.values("recipient"))
        .order_by("pk")
    )


def ask_author(author):
    """Send one notice, whatever the number of photos, without any position."""
    deadline = PhotoUpload.objects.filter(
        uploaded_by=author, position_confirm_by__gte=timezone.localdate()
    ).aggregate(first=Min("position_confirm_by"))["first"]
    gallery = GalleryPage.objects.live().first()
    notices = create_notification(
        notification_type=NOTICE,
        title=_("Do you want to keep the place of your photos?"),
        body=_(
            "Some photos you sent to the gallery contained the place where they were "
            "taken. The place is no longer in the published files: it is saved in the "
            "site, and only you see it. In your uploads you can choose to keep it or "
            "to delete it. If you do not answer by %(date)s, it is deleted."
        )
        % {"date": date_format(deadline)},
        url=gallery.full_url + gallery.reverse_subpage("my_uploads") if gallery else "",
        recipients=[author],
        channels=["email", "in_app"],
        scheduled_for=timezone.now(),  # not in a digest: there is a deadline
    )
    # Delivered here, because no schedule processes the notification queue.
    for notice in notices:
        if notice.channel == "email":
            send_email_notification(notice)
        else:
            notice.status, notice.sent_at = "sent", timezone.now()
            notice.save(update_fields=["status", "sent_at"])
