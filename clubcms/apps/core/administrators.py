"""Emails about the site itself, for the people who look after it."""

import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import override

from apps.core.mail import SuperuserEmail

logger = logging.getLogger(__name__)


def email_administrators(about, compose):
    """
    One email to each active superuser, in their language. Whether at least one left.

    ``compose`` gives the subject and the text, ``about`` is the topic for the log.
    """
    # Imported here: that module imports the pages, which import the models of this app.
    from apps.notifications.services import get_email_language

    sent = False
    host = urlsplit(settings.WAGTAILADMIN_BASE_URL).hostname
    people = get_user_model().objects.filter(is_active=True, is_superuser=True)
    for user in people.order_by("pk"):
        if not user.email:
            continue
        with override(get_email_language(user)):
            subject, text = compose()
        try:
            SuperuserEmail(f"[{host}] {subject}", text, to=[user.email]).send()
            sent = True
        except Exception as error:
            # Without the text: a mail server can repeat the address in it.
            logger.error(
                "An email about %s was not sent to user %s: %s",
                about,
                user.pk,
                type(error).__name__,
            )
    return sent
