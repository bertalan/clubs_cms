"""The periodic jobs of the site are all in apps/core/schedules.py."""

import inspect
import re
from datetime import datetime, timedelta
from importlib import import_module
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.conf import settings
from django.utils import timezone
from django.utils.module_loading import import_string
from django_q.models import Schedule

from apps.core import schedules
from apps.core.schedules import JOBS, sync_schedules

APPS = Path(settings.BASE_DIR) / "apps"
ROME = ZoneInfo("Europe/Rome")

# Functions of the tasks modules that no schedule runs, with the reason.
NOT_SCHEDULED = {
    # It would delete the push subscription of every member who received no push
    # in 90 days, also when the club sent none.
    "apps.notifications.tasks.cleanup_inactive_subscriptions",
}


def _task_functions():
    """Public functions of the tasks modules that can run without arguments."""
    for path in APPS.glob("**/tasks.py"):
        module = import_module(".".join(path.relative_to(APPS.parent).with_suffix("").parts))
        for name, function in inspect.getmembers(module, inspect.isfunction):
            parameters = inspect.signature(function).parameters.values()
            if (
                function.__module__ == module.__name__
                and not name.startswith("_")
                and all(p.default is not p.empty for p in parameters)
            ):
                yield f"{module.__name__}.{name}"


def test_every_periodic_function_is_in_the_list():
    listed = {job.func for job in JOBS.values()}
    functions = set(_task_functions())

    assert "apps.notifications.tasks.process_notification_queue" in functions
    assert functions - listed == NOT_SCHEDULED


def test_no_other_module_creates_schedules():
    creates = re.compile(r"\bSchedule\.objects\.\w*create|\bSchedule\(|import schedule\b")
    others = [
        str(path.relative_to(APPS))
        for path in APPS.glob("**/*.py")
        if "tests" not in path.parts
        and path != Path(schedules.__file__)
        and creates.search(path.read_text())
    ]
    assert others == []


@pytest.mark.parametrize("name", JOBS)
def test_job_can_run(name):
    job = JOBS[name]

    assert callable(import_string(job.func))
    # sync_schedules() recognises the jobs of the site by this prefix.
    assert job.func.startswith("apps.")
    assert job.fields["schedule_type"] != Schedule.CRON
    assert not job.setting or hasattr(settings, job.setting)


@pytest.mark.django_db
def test_migrate_creates_every_active_job():
    active = {name for name, job in JOBS.items() if job.is_active}

    assert set(Schedule.objects.values_list("name", flat=True)) == active


@pytest.mark.django_db
def test_sync_leaves_a_correct_schedule_alone():
    sync_schedules()
    before = list(Schedule.objects.order_by("pk").values())

    sync_schedules()

    assert list(Schedule.objects.order_by("pk").values()) == before


@pytest.mark.django_db
def test_sync_repairs_changed_and_double_schedules():
    sync_schedules()
    Schedule.objects.filter(name="notification-queue").update(minutes=600)
    Schedule.objects.filter(name="daily-digest").update(
        next_run=datetime(2027, 1, 5, 15, 0, tzinfo=ROME)
    )
    Schedule.objects.create(
        name="weekly-digest", func="apps.notifications.tasks.send_weekly_digest"
    )

    sync_schedules()

    assert Schedule.objects.get(name="notification-queue").minutes == 5
    assert timezone.localtime(Schedule.objects.get(name="daily-digest").next_run).hour == 7
    assert Schedule.objects.filter(name="weekly-digest").count() == 1


@pytest.mark.django_db
def test_sync_removes_jobs_that_are_off_or_no_longer_exist(settings):
    settings.FEDERATION_ENABLED = True
    sync_schedules()
    assert Schedule.objects.filter(name__startswith="federation-").count() == 3
    Schedule.objects.create(name="old-job", func="apps.events.tasks.gone")
    Schedule.objects.create(name="not-ours", func="other.package.job")

    settings.FEDERATION_ENABLED = False
    sync_schedules()

    names = set(Schedule.objects.values_list("name", flat=True))
    assert not {name for name in names if name.startswith("federation-")}
    assert "old-job" not in names
    assert "not-ours" in names


def test_first_run_is_never_immediate_and_follows_the_local_time():
    # A Tuesday. The clocks go forward on Sunday 28 March 2027.
    now = datetime(2027, 3, 23, 8, 0, tzinfo=ROME)

    assert JOBS["notification-queue"].first_run(now) == now + timedelta(minutes=5)
    assert JOBS["daily-digest"].first_run(now) == datetime(2027, 3, 24, 7, 0, tzinfo=ROME)
    assert JOBS["weekly-digest"].first_run(now) == datetime(2027, 3, 29, 7, 0, tzinfo=ROME)
    monday = datetime(2027, 3, 29, 6, 0, tzinfo=ROME)
    assert JOBS["weekly-digest"].first_run(monday) == monday.replace(hour=7)


def test_a_stopped_worker_does_not_repeat_the_missed_runs():
    assert settings.Q_CLUSTER["catch_up"] is False


@pytest.mark.django_db
def test_publish_scheduled_publishes_a_page_at_its_date():
    from wagtail.models import Page

    page = Page.objects.first().add_child(
        instance=Page(title="Winter ride", slug="winter-ride", live=False)
    )
    page.go_live_at = timezone.now() + timedelta(minutes=1)
    page.save_revision().publish()
    page.refresh_from_db()
    assert not page.live
    past = timezone.now() - timedelta(minutes=1)
    page.latest_revision.content["go_live_at"] = past.isoformat()
    page.latest_revision.approved_go_live_at = past
    page.latest_revision.save()

    schedules.publish_scheduled_pages()

    page.refresh_from_db()
    assert page.live


def test_jobs_need_every_app_that_they_use():
    for job in JOBS.values():
        assert apps.get_containing_app_config(job.func)
