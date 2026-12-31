"""
What the administrators have to know: by email, once for each series of failures and once
when the copies work again, and on the pages of the admin until it is solved.
"""

from datetime import timedelta

from django.conf import settings as site_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.administrators import email_administrators
from apps.core.backups import installation
from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.backups.places import place_of

Frequency = BackupSettings.Frequency

# After so long without a good copy something is wrong, also with one night of bad luck.
LONGEST_WAIT = {
    Frequency.DAILY: timedelta(days=2, hours=12),
    Frequency.WEEKLY: timedelta(days=9),
    Frequency.MONTHLY: timedelta(days=34),
}
# Some job of the site is due every 5 minutes.
WORKER_SILENCE = timedelta(minutes=20)


def good_copies(settings):
    """The good copies in the place in use, the newest first."""
    place = place_of(settings)
    if not place["installation"]:
        del place["installation"]  # the site cannot read its own name now
    return BackupRun.objects.filter(
        **place, state=BackupRun.State.DONE, deleted_at=None, check_problem=""
    )


def last_good_copy(settings):
    return good_copies(settings).first()


def is_overdue(settings):
    if site_settings.DEMO_SITE or settings.frequency == Frequency.OFF or installation.is_paused():
        return False
    last = last_good_copy(settings)
    since = max(settings.active_since, last.created_at) if last else settings.active_since
    return since < timezone.now() - LONGEST_WAIT[settings.frequency]


def worker_is_silent():
    """Whether the periodic jobs have missed their time: nobody is there to run them."""
    from django_q.models import Schedule

    limit = timezone.now() - WORKER_SILENCE
    return Schedule.objects.filter(next_run__lt=limit).exclude(repeats=0).exists()


# ── Emails ─────────────────────────────────────────────────────────────────


def failed(settings, problem):
    """Remember it, and tell it if nobody has been told since the last good copy."""
    settings.failing_since = settings.failing_since or timezone.now()
    if not settings.failure_told:
        last = last_good_copy(settings)
        settings.failure_told = _tell(lambda: _failure_email(problem, last))
    settings.save(update_fields=["failing_since", "failure_told"])


def worked(settings):
    told = settings.failure_told
    settings.failing_since, settings.failure_told = None, False
    settings.save(update_fields=["failing_since", "failure_told"])
    if told:
        _tell(_recovery_email)


def _tell(compose):
    """Not on a demo site, which makes a copy only when somebody asks for it by hand."""
    return not site_settings.DEMO_SITE and email_administrators("the backups", compose)


def _failure_email(problem, last):
    if last:
        moment = date_format(timezone.localtime(last.created_at), "DATETIME_FORMAT")
        state = _("The last good copy is of %(moment)s.") % {"moment": moment}
    else:
        state = _("There is no good copy in the place that you chose.")
    parts = [
        _("The site could not make or check its backup copy."),
        str(problem.label),
        state,
        _(
            "If automatic copies are on, the site tries again every night. You get one email "
            "now and one when the copies work again."
        ),
        _("The page of the backups:") + f"\n{_page()}",
    ]
    return _("The backup of the site failed"), "\n\n".join(parts)


def _recovery_email():
    parts = [
        _("The site has made a new backup copy and checked it."),
        _("The page of the backups:") + f"\n{_page()}",
    ]
    return _("The backup of the site works again"), "\n\n".join(parts)


def _page():
    return site_settings.WAGTAILADMIN_BASE_URL.rstrip("/") + reverse("backups")
