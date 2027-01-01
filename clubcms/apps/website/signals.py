"""
Signal handlers for the website app.

News: publishing a NewsPage notifies the members who want news and, if the
editor ticked the box of the page, sends a newsletter to the subscribers.

Cover images: publishing a contribution approves the image its author sent.
"""

import json
import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.html import escape, strip_tags
from django.utils.translation import gettext as _, override

from apps.core.email_links import complete_address
from apps.website.functions import NEWSLETTER, is_on
from apps.website.versions import VERSIONED, index_what_uses, use_another_version

logger = logging.getLogger(__name__)


for label in VERSIONED:
    pre_delete.connect(use_another_version, sender=label)
    post_save.connect(index_what_uses, sender=label)
    post_delete.connect(index_what_uses, sender=label)


@receiver(post_delete, sender="website.PhotoUpload")
def delete_private_photo(sender, instance, **kwargs):
    """Also runs when the upload goes away together with its user."""
    instance.discard_files()


def approve_pending_cover(sender, instance, revision, **kwargs):
    """
    Wagtail ``page_published`` handler: the author's cover image goes public.

    A signal, because workflows and scheduled publishing do not pass through
    the page editor. A cover image chosen by the staff takes precedence. If the
    file cannot be used, the page goes live without it and the cover stays pending.
    """
    from wagtail.log_actions import get_active_log_context

    from apps.website.models.uploads import PhotoUpload

    if not instance.live:  # only scheduled: Wagtail sends the signal then too
        return

    with transaction.atomic():
        covers = PhotoUpload.objects.pending().filter(page=instance.pk)
        upload = covers.select_for_update().first()
        if upload is None:
            return
        if instance.cover_image_id:
            upload.reject(_("Rejected by moderator."))
            return

        try:
            upload.approve(get_active_log_context().user)
        except ValidationError as error:
            logger.error("Cover image of page %s: %s", instance.pk, error.messages[0])
            return
        instance.cover_image = upload.image
        instance.save(update_fields=["cover_image"])
        # The editor starts from a revision, and aliases copy ``revision``.
        for item in [revision, *instance.revisions.filter(pk__gt=revision.pk)]:
            if item.as_object().cover_image_id is None:
                item.content["cover_image"] = upload.image_id
                item.save(update_fields=["content"])


def on_news_page_published(sender, instance, **kwargs):
    """
    Wagtail ``page_published`` handler for the news pages that are now online.

    The members hear about every news page, each as chosen in the notification
    settings. The newsletter leaves only if the editor ticked the box of the page.
    Each of the two happens once per page, whatever its title and language.
    """
    from apps.website.models.pages import NewsPage

    if not isinstance(instance, NewsPage):
        return
    # Wagtail sends the signal also when the page only gets a future date.
    if not instance.live:
        return
    # An alias shows the news of another page, and goes online together with it.
    if instance.alias_of_id:
        return
    # Online much later than its date, for example after a stop of the worker.
    max_age = timedelta(hours=settings.NOTIFICATION_MAX_AGE_HOURS)
    if instance.go_live_at and instance.go_live_at < timezone.now() - max_age:
        return
    # The newsletter and its archive reach people who cannot open the page.
    if instance.get_view_restrictions():
        return

    if instance.send_newsletter and is_on(NEWSLETTER):
        _send_news_by_newsletter(instance)
    _notify_members_of_news(instance)


def _news_text(page):
    """In the active language, if the page has no introduction."""
    return strip_tags(page.intro) or _("A new article has been published: %(title)s") % {
        "title": page.title,
    }


def _news_url(page):
    return complete_address(page.url or "")


def _send_news_by_newsletter(page):
    """Create a newsletter with a link to the page and hand it to the worker."""
    from apps.notifications.services import notifications_are_paused
    from apps.website.models.newsletter import NewsletterCategory, SentNewsletter

    # Sent already, perhaps with another title or in another language
    if SentNewsletter.objects.filter(news_key=page.translation_key).exists():
        return

    # One text for all subscribers, not in the language of the editor.
    with override(settings.MEMBER_EMAIL_LANGUAGE):
        body_data = [{"type": "text", "value": f"<p>{escape(_news_text(page))}</p>"}]
        if _news_url(page):
            body_data.append({
                "type": "button",
                "value": {
                    "text": _("Read the full article"),
                    "url": _news_url(page),
                    "style": "primary",
                },
            })

    # Closed without recipients: it stays in the archive, and publishing the page
    # again does not send it.
    paused = notifications_are_paused()
    newsletter = SentNewsletter.objects.create(
        subject=page.title,
        news_key=page.translation_key,
        body=json.dumps(body_data),
        # The first default category, or None
        category=NewsletterCategory.objects.filter(is_default=True).first(),
        is_public=True,
        status="sent" if paused else "draft",
        sent_at=timezone.now() if paused else None,
    )
    if paused:
        return

    try:
        from django_q.tasks import async_task

        async_task(
            "apps.website.services_newsletter.send_newsletter",
            newsletter.pk,
            requested_at=timezone.now(),
            task_name=f"auto-newsletter-{newsletter.pk}",
        )
    except Exception:
        logger.exception("Failed to queue auto-newsletter for page %s", page.pk)


def _notify_members_of_news(page):
    from apps.notifications.services import create_notification
    from apps.website.models.newsletter import NewsAnnouncement

    # A page copied together with its section goes online at once, still the same.
    if (
        type(page)
        .objects.live()
        .filter(title=page.title, display_date=page.display_date)
        .exclude(translation_key=page.translation_key)
        .exists()
    ):
        return
    if not NewsAnnouncement.objects.get_or_create(news_key=page.translation_key)[1]:
        return

    try:
        create_notification(
            notification_type="news_published",
            title=page.title,
            body=lambda: _news_text(page),
            url=_news_url(page),
            channels=["email", "push"],
            content_object=page,
        )
    except Exception:
        logger.exception("Failed to create news notification for page %s", page.pk)
