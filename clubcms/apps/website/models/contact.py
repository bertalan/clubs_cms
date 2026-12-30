"""
Copies of the messages written in the contact form.

They are personal data of people who may have no account. So they are not indexed for
the search, they never go in a log, and a daily job deletes them.
"""

from django.db import models
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _


class ContactMessage(models.Model):
    """One message, saved before its email leaves."""

    # The same lengths as in ContactForm.
    name = models.CharField(max_length=150, verbose_name=_("Name"))
    email = models.EmailField(max_length=320, verbose_name=_("Email"))
    subject = models.CharField(max_length=150, blank=True, verbose_name=_("Subject"))
    message = models.TextField(verbose_name=_("Message"))
    created_at = models.DateTimeField(
        default=timezone.now, db_index=True, verbose_name=_("Received at")
    )
    email_sent = models.BooleanField(default=False, verbose_name=_("Email sent"))

    class Meta:
        verbose_name = _("Contact message")
        verbose_name_plural = _("Contact messages")
        ordering = ["-created_at"]
        # Nobody writes or changes a message in the admin.
        default_permissions = ("view", "delete")

    def __str__(self):
        """Without personal data: the log of the admin keeps it after the deletion."""
        when = timezone.localtime(self.created_at)
        return f"{self._meta.verbose_name}, {date_format(when, 'SHORT_DATETIME_FORMAT')}"
