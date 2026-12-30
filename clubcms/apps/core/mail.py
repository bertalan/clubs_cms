"""The emails of the site to its administrators, and a demo site that sends no others."""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.core.mail.backends.smtp import EmailBackend
from django.utils.functional import lazy
from django.utils.translation import gettext as _
from django.utils.translation import override

logger = logging.getLogger(__name__)


class DemoSiteBackend(EmailBackend):
    """
    For a demo site: only what ``email_superusers`` writes leaves.

    There anybody can write the address of somebody else. The code that sends an email
    finds no error, and the pages say the truth with ``with_email_note``.
    """

    def __enter__(self):
        return self  # the parent class would already call the mail server

    def send_messages(self, email_messages):
        super().send_messages(
            [message for message in email_messages if isinstance(message, SuperuserEmail)]
        )
        return len(email_messages)


class SuperuserEmail(EmailMessage):
    """The site has a problem that only its administrators can solve."""


def email_superusers(write):
    """
    Send to each superuser what ``write()`` returns, in their language: a subject and a
    text. Return whether at least one email left.
    """
    # That module imports the pages, which import this one.
    from apps.notifications.services import get_email_language

    sent = False
    for user in get_user_model().objects.filter(is_active=True, is_superuser=True):
        if not user.email:
            continue
        with override(get_email_language(user)):
            subject, text = write()
        try:
            SuperuserEmail(subject, text, to=[user.email]).send()
            sent = True
        except Exception as error:
            # Without the text: a mail server can repeat the address in it.
            logger.error(
                "An email to the administrators was not sent to user %s: %s",
                user.pk,
                type(error).__name__,
            )
    return sent


def email_note():
    return _("(This is a demo: it sends no emails.)") if settings.DEMO_SITE else ""


def _with_email_note(text):
    return f"{text} {email_note()}" if settings.DEMO_SITE else str(text)


# For a text that promises an email: on a demo site it also says that none leaves.
with_email_note = lazy(_with_email_note, str)
