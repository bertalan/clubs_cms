"""
The places where photos were taken, when the author has to confirm them.

Photos sent before members could choose carried their position in the file.
``clean_photo_uploads`` moves it to the database, where it waits for the answer
of the author until ``PhotoUpload.position_confirm_by``.
"""

import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, override

from apps.notifications.models import NotificationQueue
from apps.notifications.services import (
    create_notification,
    get_email_language,
    send_email_notification,
)
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

logger = logging.getLogger(__name__)

NOTICE = "photo_position"


def delete_expired_positions():
    """Daily job: delete the positions that nobody confirmed in time."""
    expired = PhotoUpload.objects.filter(position_confirm_by__lt=timezone.localdate())
    count = expired.update(latitude=None, longitude=None, position_confirm_by=None)
    logger.info("Deleted %s photo positions that were not confirmed", count)


def gallery_online():
    """The page with "My uploads", the only place where an author can answer, or None."""
    return GalleryPage.objects.live().first()


def authors_to_ask(author_ids=()):
    """
    Active authors with a position to confirm who have not received the notice.

    An email that failed or was skipped told nobody. Who turned emails off has
    the notice on the site.

    ``author_ids`` adds authors of positions that are not in the database yet.
    """
    waiting = PhotoUpload.objects.filter(position_confirm_by__gte=timezone.localdate())
    notices = NotificationQueue.objects.filter(notification_type=NOTICE)
    emails = notices.filter(channel="email", status__in=("pending", "sending", "sent"))
    return (
        get_user_model()
        .objects.filter(
            Q(pk__in=waiting.values("uploaded_by")) | Q(pk__in=author_ids),
            is_active=True,
        )
        .exclude(pk__in=emails.values("recipient"))
        .exclude(
            email_notifications=False,
            pk__in=notices.filter(channel="in_app").values("recipient"),
        )
        .order_by("pk")
    )


@transaction.atomic
def ask_author(author):
    """
    Send one notice, whatever the number of photos, without any position.

    Only while ``gallery_online()`` gives a page, because the notice asks a question.
    In the language of the author's emails, not of the command that calls it.
    Return the status of the email, or None if the author turned emails off.

    In one transaction: a run stopped while it sends leaves no email that looks
    as if it still waits, and the next run asks this author again.
    """
    channels = ["email"]
    if not author.notifications.filter(notification_type=NOTICE, channel="in_app").exists():
        channels.append("in_app")
    deadline = PhotoUpload.objects.filter(
        uploaded_by=author, position_confirm_by__gte=timezone.localdate()
    ).aggregate(first=Min("position_confirm_by"))["first"]
    with override(get_email_language(author)):
        gallery = gallery_online().localized
        notices = create_notification(
            notification_type=NOTICE,
            title=_("Do you want to keep the place of your photos?"),
            body=_(
                "Some photos you sent to the site contained the place where they were "
                "taken. The place is no longer in the published files: it is saved in "
                "the site, and only you see it. In your uploads you can choose to keep "
                "it or to delete it. If you do not answer by %(date)s, it is deleted."
            )
            % {"date": date_format(deadline)},
            url=gallery.full_url + gallery.reverse_subpage("my_uploads"),
            recipients=[author],
            channels=channels,
            scheduled_for=timezone.now(),  # not in a digest: there is a deadline
        )
    # Delivered here, because no schedule processes the notification queue.
    result = None
    for notice in notices:
        if notice.channel == "email":
            send_email_notification(notice)
            result = notice.status
        else:
            notice.status, notice.sent_at = "sent", timezone.now()
            notice.save(update_fields=["status", "sent_at"])
    return result
