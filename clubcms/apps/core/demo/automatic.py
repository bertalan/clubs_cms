"""
The reload that a demo site does by itself, every ``DEMO_RESET_MINUTES``.

On the site of a real club it would delete the members every half hour. So the setting is
not enough: a superuser must first reload the site by hand, on the page that asks for its
name. That reload creates the schedule, and without the schedule nothing starts.

The schedule has the address of the site in it. A club can begin from a copy of a demo,
with its database and its settings: there the address is another one, and the schedule
counts for nothing. When the address or the setting changes the schedule goes, and the
first reload by hand is needed again.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import Error, connection
from django.utils import timezone
from django_q.models import Schedule

from apps.core.secret_field import is_unreadable

NAME = "demo-reset"
FUNCTION = "apps.core.demo.automatic.run"
# The worker can start a turn up to half a minute late. Later than this it does not run.
MAX_DELAY = timedelta(minutes=2)

logger = logging.getLogger(__name__)


def minutes():
    """How often the site reloads itself: 0 is never."""
    return settings.DEMO_RESET_MINUTES if settings.DEMO_SITE else 0


def address():
    """What makes this site different from a copy of it."""
    return ",".join(settings.ALLOWED_HOSTS)


def _schedule():
    if not minutes():
        return None
    return Schedule.objects.filter(name=NAME, args=repr(address())).first()


def is_armed():
    return _schedule() is not None


def arm():
    """After a reload by hand. A schedule that is already there keeps its times."""
    sync()
    if minutes():
        Schedule.objects.get_or_create(
            name=NAME,
            args=repr(address()),
            defaults={
                "func": FUNCTION,
                "schedule_type": Schedule.MINUTES,
                "minutes": minutes(),
                "repeats": -1,
                "next_run": timezone.now() + timedelta(minutes=minutes()),
            },
        )


def sync():
    """Make the schedule follow the settings. It never creates one."""
    schedules = Schedule.objects.filter(name=NAME)
    schedules.exclude(args=repr(address())).delete()
    if minutes():
        schedules.exclude(minutes=minutes()).update(
            minutes=minutes(), next_run=timezone.now() + timedelta(minutes=minutes())
        )
    else:
        schedules.delete()


def start_web():
    """
    When the web process starts. The worker knows only the settings of its own start: if
    nobody restarts it, it would go on with the old ones and delete everything.
    """
    try:
        sync()
    except Error:  # no database yet, or no tables
        logger.warning("The schedule of the demo was not checked", exc_info=True)
    finally:
        connection.close()  # a server that forks must not share it


def run(*armed_for):
    """
    The job of the schedule, which passes its address: ``is_armed`` compares it. It only
    puts a reload in the queue, where the work has more time than a periodic job. A reload
    that fails leaves the site as it is, and the next turn tries again.
    """
    from apps.core.demo import reload

    sync()
    if not is_armed():
        return "off"
    try:
        reload.start(user=None)
    except reload.AlreadyRunning:
        return "already running"
    return "queued"


def live_payments():
    """
    Whether the site can take real money, or has the keys for it. Then it is not a demo,
    whatever the settings say, and a reload would delete the keys.
    """
    from apps.website.models import PaymentSettings

    live = [f.attname for f in PaymentSettings._meta.concrete_fields if "_live_" in f.name]
    return any(
        row.payment_mode != "test" or any(_is_saved(getattr(row, name)) for name in live)
        for row in PaymentSettings.objects.all()
    )


def _is_saved(value):
    """Also a key that this server cannot read, because its SECRET_KEY has changed."""
    return bool(value) or is_unreadable(value)


def is_late():
    """Whether two turns went by without a complete reload."""
    from apps.core.demo import reload

    last = reload.last_complete()
    return last is None or last < timezone.now() - timedelta(minutes=2 * minutes())


def next_run():
    """When what visitors write goes away, or None if nobody can promise it."""
    schedule = _schedule()
    if schedule is None or live_payments() or is_late():
        return None
    is_missed = schedule.next_run < timezone.now() - MAX_DELAY
    return None if is_missed else schedule.next_run


def countdown():
    """For the template ``includes/demo_countdown.html``."""
    return {"demo_next_run": next_run(), "demo_minutes": minutes()}


def overview():
    """What the admin says about it."""
    from apps.core.demo import reload

    return {
        "minutes": minutes(),
        "is_armed": is_armed(),
        "is_elsewhere": reload.last_address() not in (None, address()),
        "live_payments": live_payments(),
        "last_complete": reload.last_complete(),
        "next_run": next_run(),
    }
