"""
What the staff and the authors hear about the photos sent to the gallery.

One message for many photos: a member can send twenty of them together, and the staff
decide about them one at a time.
"""

import logging
from collections import Counter
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext, override

from apps.notifications.models import STAFF_TASK, NotificationQueue
from apps.notifications.services import (
    create_notification,
    get_email_language,
    notifications_are_paused,
)
from apps.website.models.uploads import PhotoUpload

logger = logging.getLogger(__name__)

DECIDED = "photo_approved"  # also for the photos that are not approved

# The decisions of this time leave together. Who chose a digest gets them there.
TOGETHER = timedelta(minutes=30)
# A notice this close to its time is not changed: the job that sends it may have read it.
TOO_LATE = timedelta(minutes=1)


def tell_staff(gallery, upload):
    """
    Tell the staff that photos wait. Call it once, with one of the photos sent together.

    Not to the author, who knows, and who keeps a notice about the photos of the others.
    The notice has no names: the queue of the photos shows them, after the sign-in.
    """
    try:
        if notifications_are_paused():
            return
        staff = (
            get_user_model()
            .objects.filter(is_staff=True, is_active=True)
            .exclude(email="")
            .exclude(pk=upload.uploaded_by_id)
            .select_related("wagtail_userprofile")
        )
        _write_to(list(staff), gallery, upload)
    except Exception:
        # The photo is safe, and the staff also see it in the home of the admin.
        logger.exception("Failed to tell the staff about photo %s", upload.pk)


def correct_staff_notices(gallery, upload):
    """After a decision: what has not left yet must not talk about photos already decided."""
    try:
        if notifications_are_paused():
            return
        unsent = _unsent().select_related("recipient__wagtail_userprofile")
        # One each, also for who has two because two members sent photos together
        _write_to({notice.recipient for notice in unsent}, gallery, upload)
    except Exception:
        logger.exception("Failed to correct the notices about photo %s", upload.pk)


def _unsent():
    return NotificationQueue.objects.filter(
        notification_type=STAFF_TASK,
        content_type=ContentType.objects.get_for_model(PhotoUpload),
        status="pending",
    )


def _write_to(people, gallery, upload):
    """Say to each of them how many photos of the others wait, in place of the last notice."""
    if not people:
        return
    # A cover waits with its page, and not with the photos.
    authors = PhotoUpload.objects.pending().filter(page=None).values_list("uploaded_by", flat=True)
    waiting = Counter(authors)
    url = gallery.full_url + gallery.reverse_subpage("moderation_queue")
    with transaction.atomic():
        _unsent().filter(recipient__in=people).delete()
        for person in people:
            number = waiting.total() - waiting[person.pk]
            if number:
                create_notification(
                    notification_type=STAFF_TASK,
                    title=lambda: _("Photos to check"),
                    body=lambda: ngettext(
                        "%(number)d photo sent by the members waits for your decision.",
                        "%(number)d photos sent by the members wait for your decision.",
                        number,
                    )
                    % {"number": number},
                    url=url,
                    recipients=[person],
                    channels=["email"],
                    content_object=upload,
                )


def tell_author(gallery, upload, moderator, reason=""):
    """Tell who sent a photo what the staff decided, after the commit."""
    author = upload.uploaded_by
    try:
        if author == moderator or not author.is_active or notifications_are_paused():
            return
        with override(get_email_language(author)), transaction.atomic():
            line = _decision(upload, reason)
            waiting = (
                NotificationQueue.objects.select_for_update()
                .filter(
                    recipient=author,
                    notification_type=DECIDED,
                    status="pending",
                    scheduled_for__gt=timezone.now() + TOO_LATE,
                )
                .first()
            )
            if waiting:
                # A digest shows the first words only: what needs an answer goes there.
                lines = [waiting.body, line] if upload.is_approved else [line, waiting.body]
                waiting.body = "\n".join(lines)
                waiting.save(update_fields=["body"])
                return
            page = gallery.localized
            create_notification(
                notification_type=DECIDED,
                title=_("The staff have checked your photos"),
                body=line,
                url=page.full_url + page.reverse_subpage("my_uploads"),
                recipients=[author],
                channels=["email"],
                # With a digest the time is the one of the digest
                scheduled_for=timezone.now() + TOGETHER
                if author.digest_frequency == "immediate"
                else None,
            )
    except Exception:
        # The decision is taken, and the author sees it in the page of the uploads.
        logger.exception("Failed to tell the author about photo %s", upload.pk)


def _decision(upload, reason):
    if upload.is_approved:
        text = _("Approved: {title}.")
    elif reason:
        text = _("Not approved: {title}. Reason: {reason}")
    else:
        text = _("Not approved: {title}.")
    return text.format(title=upload.title, reason=reason)
