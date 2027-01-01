"""
The periodic jobs of the site, all in one list.

``migrate`` copies the list to the schedules of Django-Q2, so a new job needs only
one more line in ``JOBS``. The cron type of Django-Q2 is not used because it needs
croniter.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

MONDAY = 0


def publish_scheduled_pages():
    call_command("publish_scheduled")


def delete_expired_cache():
    """The cache in the database deletes an old row only when somebody asks for it again."""
    table = connection.ops.quote_name(settings.CACHES["default"]["LOCATION"])
    with connection.cursor() as cursor:
        cursor.execute(f"DELETE FROM {table} WHERE expires < %s", [timezone.now()])


@dataclass(frozen=True)
class Job:
    """
    A function that runs every ``minutes``, or once a day ``at`` a local time, or
    once a week if it also has a ``weekday``. With a ``setting`` the job exists
    only while that setting is true.
    """

    func: str
    minutes: int | None = None
    at: time | None = None
    weekday: int | None = None
    setting: str = ""

    @property
    def is_active(self):
        return not self.setting or bool(getattr(settings, self.setting))

    @property
    def fields(self):
        if self.at is None:
            schedule_type = "I"  # Schedule.MINUTES
        else:
            schedule_type = "D" if self.weekday is None else "W"
        return {
            "func": self.func,
            "schedule_type": schedule_type,
            "minutes": self.minutes,
            "repeats": -1,
        }

    def first_run(self, now: datetime):
        """Never at once: during a deploy the worker may still have the old code."""
        if self.at is None:
            return now + timedelta(minutes=self.minutes)
        now = timezone.localtime(now)
        run = datetime.combine(now, self.at, tzinfo=now.tzinfo)
        if self.weekday is not None:
            run += timedelta(days=(self.weekday - now.weekday()) % 7)
        if run <= now:
            run += timedelta(days=1 if self.weekday is None else 7)
        return run

    def matches(self, schedule):
        if any(getattr(schedule, name) != value for name, value in self.fields.items()):
            return False
        if schedule.next_run is None:
            return False
        run = timezone.localtime(schedule.next_run)
        return (self.at is None or run.time() == self.at) and (
            self.weekday is None or run.weekday() == self.weekday
        )


JOBS = {
    "notification-queue": Job(
        "apps.notifications.tasks.process_notification_queue", minutes=5
    ),
    "daily-digest": Job("apps.notifications.tasks.send_daily_digest", at=time(7)),
    "weekly-digest": Job(
        "apps.notifications.tasks.send_weekly_digest", at=time(7), weekday=MONDAY
    ),
    # Before the digests, so that they include the reminders of the day.
    "membership-expiry": Job(
        "apps.notifications.tasks.check_expiring_memberships", at=time(6)
    ),
    # In the morning, after the digests: people read it, and the staff see an error.
    "ask-helpers": Job("apps.mutual_aid.question.ask_helpers", at=time(10)),
    "bank-transfer-expiry": Job(
        "apps.events.tasks.expire_pending_bank_transfers", minutes=60
    ),
    "publish-scheduled-pages": Job(
        "apps.core.schedules.publish_scheduled_pages", minutes=5
    ),
    "send-scheduled-newsletters": Job(
        "apps.website.services_newsletter.send_scheduled_newsletters", minutes=5
    ),
    # Every night: the job reads the settings and decides if a copy or a check is due.
    "site-backup": Job("apps.core.backups.jobs.nightly", at=time(2)),
    "cleanup-notifications": Job(
        "apps.notifications.tasks.cleanup_old_notifications", at=time(3)
    ),
    "cleanup-contact-messages": Job(
        "apps.website.services_contact.delete_old_messages", at=time(3, 5)
    ),
    "cleanup-newsletter-addresses": Job(
        "apps.website.services_subscription.delete_unconfirmed", at=time(3, 25)
    ),
    "deletion-requests": Job("apps.members.deletion.tell_about_waiting", minutes=60),
    "delete-former-members": Job(
        "apps.members.retention.delete_former_members", at=time(3, 40)
    ),
    "clean-past-registrations": Job(
        "apps.events.retention.clean_past_registrations", at=time(3, 45)
    ),
    "cleanup-card-checks": Job(
        "apps.website.services_verification.delete_old_checks", at=time(3, 35)
    ),
    "cleanup-push-devices": Job(
        "apps.notifications.tasks.cleanup_inactive_subscriptions", at=time(3, 10)
    ),
    "delete-unconfirmed-photo-positions": Job(
        "apps.website.services_photos.delete_expired_positions", at=time(3, 15)
    ),
    "delete-held-photos": Job(
        "apps.core.held_photos.delete_old_held_photos", at=time(3, 20)
    ),
    "cleanup-aid-requests": Job(
        "apps.mutual_aid.services.delete_old_requests", at=time(3, 25)
    ),
    "cleanup-cache": Job("apps.core.schedules.delete_expired_cache", at=time(3, 50)),
    "library-vulnerabilities": Job(
        "apps.core.vulnerabilities.check_libraries",
        at=time(5),
        weekday=MONDAY,
        setting="VULNERABILITY_CHECK",
    ),
    # The first three do nothing while the club has the exchange switched off.
    "federation-sync-events": Job(
        "apps.federation.sync.tasks.sync_all_clubs", minutes=60
    ),
    # Once a day, or the partners could follow the choice of one person.
    "federation-count-interests": Job(
        "apps.federation.interest.count_interests", at=time(4)
    ),
    "federation-sync-interests": Job(
        "apps.federation.sync.tasks.sync_interest_counts", minutes=60
    ),
    "federation-cleanup": Job(
        "apps.federation.sync.tasks.cleanup_past_events", at=time(3, 30)
    ),
}


def sync_schedules(**kwargs):
    """
    Make the schedules equal to ``JOBS``. Runs after every ``migrate``.

    A correct schedule keeps its next run. Schedules of functions of the site that
    are off or not in the list are deleted; those of other packages stay.
    """
    from django_q.models import Schedule

    from apps.core.demo import automatic
    from apps.notifications.models import NotificationQueue
    from apps.notifications.services import skip_old_notifications

    # ``migrate <app>`` on a new database can end before these tables exist.
    needed = {Schedule._meta.db_table, NotificationQueue._meta.db_table}
    if not needed <= set(connection.introspection.table_names()):
        return

    # During a deploy the worker can still have the code without the age limit.
    skip_old_notifications()

    active = {name: job for name, job in JOBS.items() if job.is_active}
    ours = Schedule.objects.filter(func__startswith="apps.").exclude(name=automatic.NAME)
    ours.exclude(name__in=active).delete()
    # The reload of a demo site is not in the list: only a superuser can start it.
    automatic.sync()
    now = timezone.now()
    for name, job in active.items():
        existing = list(Schedule.objects.filter(name=name))
        if len(existing) == 1 and job.matches(existing[0]):
            continue
        Schedule.objects.filter(name=name).delete()
        Schedule.objects.create(name=name, next_run=job.first_run(now), **job.fields)
