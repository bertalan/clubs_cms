"""When the jobs that delete personal data ran."""

from datetime import timedelta

from django.db import models
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

# A daily job that runs later than this was off for a while.
NORMAL_PAUSE = timedelta(days=2)

# When nobody knows how long it was off. The longest notice that the site gives.
UNKNOWN_PAUSE = timedelta(days=30)


class LastRun(models.Model):
    """
    The last run of a job that deletes for good after a notice.

    The days of a notice are for people to do something. While the site is off nobody can,
    and a restored copy goes back to old dates. So these days do not count.
    """

    job = models.CharField(max_length=50, primary_key=True, verbose_name=_("Name"))
    at = models.DateTimeField(verbose_name=_("Date"))

    class Meta:
        verbose_name = _("Last run")
        verbose_name_plural = _("Last runs")

    def __str__(self):
        when = date_format(timezone.localtime(self.at), "SHORT_DATETIME_FORMAT")
        return f"{self.job}: {when}"

    @classmethod
    def note(cls, job):
        """
        Note that the job runs now. Return how long it was off, zero for a normal pause.

        Call it in the same transaction that moves the dates, or an error could lose them.
        """
        now = timezone.now()
        last = cls.objects.select_for_update().filter(pk=job).first()
        cls.objects.update_or_create(pk=job, defaults={"at": now})
        pause = now - last.at if last else UNKNOWN_PAUSE
        return pause if pause > NORMAL_PAUSE else timedelta()
