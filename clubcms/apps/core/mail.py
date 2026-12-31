"""A demo site sends no emails, except those to its administrators."""

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends.smtp import EmailBackend
from django.utils.functional import lazy
from django.utils.translation import gettext as _


class DemoSiteBackend(EmailBackend):
    """
    For a demo site: only what ``email_administrators`` writes leaves.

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


def email_note():
    return _("(This is a demo: it sends no emails.)") if settings.DEMO_SITE else ""


def _with_email_note(text):
    return f"{text} {email_note()}" if settings.DEMO_SITE else str(text)


# For a text that promises an email: on a demo site it also says that none leaves.
with_email_note = lazy(_with_email_note, str)
