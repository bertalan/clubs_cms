"""What the owner of the site chooses, and what happened."""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from apps.core.backups.problems import Problem
from apps.core.secret_field import SecretField

SECRETS = "apps.core.backups"


class Destination(models.TextChoices):
    LOCAL = "local", _("This server")
    S3 = "s3", _("Cloud storage: Amazon S3 or a compatible service")


class BackupSettings(models.Model):
    """One row for the whole installation: use ``load()``."""

    class Frequency(models.TextChoices):
        OFF = "off", _("Never")
        DAILY = "daily", _("Every day")
        WEEKLY = "weekly", _("Every week")
        MONTHLY = "monthly", _("Every month")

    destination = models.CharField(
        _("Where the copies go"), max_length=10, choices=Destination, default=Destination.LOCAL
    )
    frequency = models.CharField(
        _("How often"), max_length=10, choices=Frequency, default=Frequency.WEEKLY,
        help_text=_("The copy starts at night, at 2:00. If it fails, it tries again the next night."),
    )
    keep = models.PositiveSmallIntegerField(
        _("Copies to keep"), default=4,
        validators=[MinValueValidator(2), MaxValueValidator(60)],
        help_text=_(
            "From 2 to 60. The oldest ones are deleted, but only after a new copy has been "
            "made and checked."
        ),
    )

    s3_endpoint = models.CharField(
        _("Address of the service"), max_length=200, blank=True,
        help_text=_(
            "It begins with https:// and your service gives it to you. Leave it empty for "
            "Amazon S3."
        ),
    )
    s3_region = models.CharField(
        _("Region"), max_length=60, blank=True,
        help_text=_("The place of the bucket, as the service writes it. Example: eu-south-1"),
    )
    s3_bucket = models.CharField(
        _("Bucket"), max_length=63, blank=True,
        help_text=_("Make one only for these copies, and make sure that it is not public."),
    )
    s3_folder = models.CharField(
        _("Folder in the bucket"), max_length=100, blank=True,
        help_text=_("Optional. Use it if the bucket also holds other things."),
    )
    s3_key_id = models.CharField(
        _("Key ID"), max_length=200, blank=True,
        help_text=_("Some services call it access key. It is not the secret one."),
    )
    s3_secret = SecretField(
        _("Secret key"), context=SECRETS, blank=True, max_length=500,
        help_text=_(
            "The service shows it once, when you create the key. The site keeps it encrypted "
            "and never shows it again."
        ),
    )

    recovery_key = SecretField(context=SECRETS, blank=True, editable=False)
    recovery_key_since = models.DateTimeField(null=True, blank=True, editable=False)
    # Shown to somebody who has not confirmed yet to have it on paper.
    new_recovery_key = SecretField(context=SECRETS, blank=True, editable=False)

    active_since = models.DateTimeField(default=timezone.now, editable=False)
    last_check = models.DateTimeField(null=True, blank=True, editable=False)
    # Names at the destination. The next copy sends them again.
    damaged_files = models.JSONField(default=list, editable=False)
    failing_since = models.DateTimeField(null=True, blank=True, editable=False)
    failure_told = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = _("Backup settings")
        verbose_name_plural = _("Backup settings")
        default_permissions = ()

    def __str__(self):
        return str(_("Backup settings"))

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class BackupRun(models.Model):
    """One copy, from the request to the day it is deleted."""

    class State(models.TextChoices):
        WAITING = "waiting", _("Waiting for the background worker")
        RUNNING = "running", _("At work")
        DONE = "done", _("Finished")
        FAILED = "failed", _("Not completed")

    class Step(models.TextChoices):
        DATABASE = "database", _("Saving the database")
        FILES = "files", _("Saving the images, the documents and the private files")
        CHECK = "check", _("Checking the copy")

    ACTIVE = (State.WAITING, State.RUNNING)

    state = models.CharField(max_length=10, choices=State, default=State.WAITING, editable=False)
    step = models.CharField(max_length=10, choices=Step, blank=True, editable=False)
    by_hand = models.BooleanField(default=False, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", editable=False,
    )
    job = models.CharField(max_length=40, blank=True, editable=False)

    # Where. Each recovery key has its own copies, and each installation too: after a restore
    # on another server the copies made before are not the ones of this site.
    destination = models.CharField(max_length=10, choices=Destination, editable=False)
    place = models.CharField(max_length=400, blank=True, editable=False)
    key_name = models.CharField(max_length=20, blank=True, editable=False)
    installation = models.CharField(max_length=20, blank=True, editable=False)

    created_at = models.DateTimeField(default=timezone.now, db_index=True, editable=False)
    finished_at = models.DateTimeField(null=True, blank=True, editable=False)
    copy_id = models.CharField(max_length=40, blank=True, editable=False)
    size = models.BigIntegerField(null=True, blank=True, editable=False)
    sent = models.BigIntegerField(null=True, blank=True, editable=False)
    files = models.PositiveIntegerField(null=True, blank=True, editable=False)

    # Values of ``Problem``, not as choices: a better sentence needs no migration. Of a
    # finished copy ``problem`` is only a warning: the copy is good.
    problem = models.CharField(max_length=20, blank=True, editable=False)
    detail = models.CharField(max_length=200, blank=True, editable=False)

    checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    check_problem = models.CharField(max_length=20, blank=True, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Backup")
        verbose_name_plural = _("Backups")
        default_permissions = ()

    def __str__(self):
        when = timezone.localtime(self.created_at)
        return self.copy_id or date_format(when, "SHORT_DATETIME_FORMAT")

    @property
    def folder(self):
        """Where a person finds it at the service."""
        return "/".join(filter(None, [self.place, self.key_name, self.installation]))

    @property
    def is_active(self):
        return self.state in self.ACTIVE

    @property
    def is_good(self):
        return self.state == self.State.DONE and not self.deleted_at and not self.check_problem

    @property
    def problem_text(self):
        return Problem(self.problem).label if self.problem else ""

    @property
    def check_problem_text(self):
        return Problem(self.check_problem).label if self.check_problem else ""
