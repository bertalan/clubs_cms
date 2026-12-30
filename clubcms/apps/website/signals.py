"""
Signal handlers for the website app.

Auto-newsletter: when a NewsPage is published, create a SentNewsletter
with StreamField body and queue it for async sending to all subscribers.
Also triggers the notification system for registered users.

Cover images: publishing a contribution approves the image its author sent.
"""

import json
import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.html import escape, strip_tags
from django.utils.translation import gettext as _, override

logger = logging.getLogger(__name__)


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
    Wagtail ``page_published`` signal handler.

    Only acts on NewsPage instances. Creates a SentNewsletter campaign
    with a StreamField body and dispatches it asynchronously via Django-Q2.
    """
    from apps.website.models.pages import NewsPage

    if not isinstance(instance, NewsPage):
        return
    # Wagtail sends the signal also when the page only gets a future date.
    if not instance.live:
        return
    # Online much later than its date, for example after a stop of the worker.
    max_age = timedelta(hours=settings.NOTIFICATION_MAX_AGE_HOURS)
    if instance.go_live_at and instance.go_live_at < timezone.now() - max_age:
        return
    # The newsletter and its archive reach people who cannot open the page.
    if instance.get_view_restrictions():
        return

    from apps.website.models.newsletter import NewsletterCategory, SentNewsletter

    # Announced already, perhaps with another title or in another language
    subject = instance.title
    if SentNewsletter.objects.filter(
        Q(news_key=instance.translation_key) | Q(subject=subject)
    ).exists():
        return

    # Build intro text for plain-text fallback and notification
    intro = ""
    if hasattr(instance, "intro") and instance.intro:
        intro = strip_tags(str(instance.intro))

    def text():
        return intro or _("A new article has been published: %(title)s") % {
            "title": instance.title,
        }


    # Build StreamField body as JSON
    base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
    page_url = f"{base_url}{instance.url}" if instance.url else ""

    # One text for all subscribers, not in the language of the editor.
    with override(settings.MEMBER_EMAIL_LANGUAGE):
        body_data = [{"type": "text", "value": f"<p>{escape(text())}</p>"}]
        if page_url:
            body_data.append({
                "type": "button",
                "value": {
                    "text": _("Read the full article"),
                    "url": page_url,
                    "style": "primary",
                },
            })

    # Pick the first default category (or None)
    default_category = NewsletterCategory.objects.filter(is_default=True).first()

    from apps.notifications.services import notifications_are_paused

    # Closed without recipients: it stays in the archive, and publishing the page
    # again does not announce it.
    paused = notifications_are_paused()
    newsletter = SentNewsletter.objects.create(
        subject=subject,
        news_key=instance.translation_key,
        body=json.dumps(body_data),
        category=default_category,
        is_public=True,
        status="sent" if paused else "draft",
        sent_at=timezone.now() if paused else None,
    )
    if paused:
        return

    # Queue async send via Django-Q2
    try:
        from django_q.tasks import async_task

        async_task(
            "apps.website.services_newsletter.send_newsletter",
            newsletter.pk,
            requested_at=timezone.now(),
            task_name=f"auto-newsletter-{newsletter.pk}",
        )
    except Exception:
        logger.exception(
            "Failed to queue auto-newsletter for page %s", instance.pk,
        )

    # Also notify registered users via notification system
    try:
        from apps.notifications.services import create_notification

        base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
        create_notification(
            notification_type="news_published",
            title=instance.title,
            body=text,
            url=f"{base_url}{instance.url}" if instance.url else "",
            channels=["email", "push"],
            content_object=instance,
        )
    except Exception:
        logger.exception(
            "Failed to create news notification for page %s", instance.pk,
        )
