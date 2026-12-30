"""
The reload that a demo site does by itself, every ``DEMO_RESET_MINUTES``.

On the site of a real club it would delete the members every half hour. So the setting is
not enough: a superuser must first reload the site by hand, on the page that asks for its
name. That reload creates the schedule, and without the schedule nothing starts. When the
setting goes away the schedule goes too, and the first reload by hand is needed again.
"""

from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django_q.models import Schedule

NAME = "demo-reset"
FUNCTION = "apps.core.demo.automatic.run"


def minutes():
    """How often the site reloads itself: 0 is never."""
    return settings.DEMO_RESET_MINUTES if settings.DEMO_SITE else 0


def _schedule():
    return Schedule.objects.filter(name=NAME).first() if minutes() else None


def is_armed():
    return _schedule() is not None


def arm():
    """After a reload by hand. A schedule that is already there keeps its times."""
    if minutes():
        Schedule.objects.get_or_create(
            name=NAME,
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
    if minutes():
        schedules.exclude(minutes=minutes()).update(
            minutes=minutes(), next_run=timezone.now() + timedelta(minutes=minutes())
        )
    else:
        schedules.delete()


def run():
    """
    The job of the schedule. It only puts a reload in the queue, where the work has more
    time than a periodic job. A reload that fails leaves the site as it is, and the next
    turn tries again.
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
    """Whether the site can take real money. Then it is not a demo, whatever the settings say."""
    from apps.website.models import PaymentSettings

    return PaymentSettings.objects.filter(
        ~Q(payment_mode="test") | Q(stripe_live_enabled=True) | Q(paypal_live_enabled=True)
    ).exists()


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
    return schedule.next_run


def countdown():
    """For the template ``includes/demo_countdown.html``."""
    return {"demo_next_run": next_run(), "demo_minutes": minutes()}


def overview():
    """What the admin says about it."""
    from apps.core.demo import reload

    return {
        "minutes": minutes(),
        "is_armed": is_armed(),
        "live_payments": live_payments(),
        "last_complete": reload.last_complete(),
        "next_run": next_run(),
    }
