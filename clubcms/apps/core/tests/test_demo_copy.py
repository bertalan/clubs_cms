"""The database of a demo on another site, and a worker that nobody restarted: nothing is deleted."""

import importlib

import pytest
from django.db import OperationalError
from django.urls import reverse
from django_q.models import OrmQ, Schedule

from apps.core.demo import automatic, reload
from apps.core.demo.reload import Problem, State
from apps.core.schedules import sync_schedules
from apps.website.models import FAQ

from .test_demo_automatic import (  # noqa: F401
    admin,
    armed,
    copies,
    every_half_hour,
    quick_load,
    superuser,
)
from .test_reload_demo import demo_site, queue  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture()
def move(settings):
    """A club that begins from the demo: its database and its .env, with a new domain."""

    def go():
        settings.ALLOWED_HOSTS = ["club.example.org", "testserver"]
        FAQ.objects.create(question="Of the club", answer="-")

    return go


def schedules():
    return Schedule.objects.filter(name=automatic.NAME)


# ── Another address ────────────────────────────────────────────────────────


@pytest.mark.parametrize("step", [sync_schedules, automatic.run, lambda: automatic.start_web()])
def test_a_copy_of_the_site_is_not_armed(armed, move, step, monkeypatch):  # noqa: F811
    monkeypatch.setattr(automatic.connection, "close", lambda: None)
    assert automatic.is_armed()
    move()
    assert not automatic.is_armed()
    assert automatic.next_run() is None

    step()

    assert not schedules().exists()
    assert not OrmQ.objects.exists()


def test_a_schedule_of_an_earlier_version_is_not_armed(armed):  # noqa: F811
    schedules().update(args=None)
    assert not automatic.is_armed()

    assert automatic.run() == "off"

    assert not schedules().exists()
    assert not OrmQ.objects.exists()


def test_the_schedule_itself_still_works(armed, monkeypatch):  # noqa: F811
    """The library reads the arguments of the function from the text of the schedule."""
    from django_q import scheduler

    monkeypatch.setattr(scheduler, "close_old_django_connections", lambda: None)
    schedules().update(next_run=armed.next_run.replace(year=2020))
    scheduler.scheduler()

    (job,) = [job for job in OrmQ.objects.all() if job.task["func"] == automatic.FUNCTION]
    assert automatic.run(*job.task["args"]) == "queued"


@pytest.mark.parametrize("by_hand", [True, False])
def test_a_request_in_the_queue_of_the_copy_does_nothing(
    admin, superuser, armed, move, by_hand  # noqa: F811
):
    request = queue(superuser if by_hand else None)
    move()

    assert reload.run(*request) == "nothing to do"

    assert FAQ.objects.filter(question="Of the club").exists()
    assert reload.last_reload().problem == Problem.ELSEWHERE
    assert str(Problem.ELSEWHERE.label) in admin.get(reverse("reload_demo")).text


def test_a_request_of_an_earlier_version_does_nothing(superuser, quick_load):  # noqa: F811
    request = queue(superuser)
    note = reload._last_note()
    del note.data["address"]
    note.save()

    assert reload.run(*request) == "nothing to do"
    assert FAQ.objects.exists()


@pytest.mark.parametrize("page", ["reload_demo", "wagtailadmin_home"])
@pytest.mark.parametrize("step", [lambda: None, sync_schedules])
def test_a_superuser_reads_why_it_is_off(admin, armed, move, page, step):  # noqa: F811
    text = "The last reload was for another address"
    assert text not in admin.get(reverse(page)).text

    move()
    step()

    assert text in admin.get(reverse(page)).text


def test_a_reload_by_hand_arms_the_new_address(superuser, armed, move):  # noqa: F811
    move()
    sync_schedules()

    assert reload.run(*queue(superuser)) == State.DONE

    assert automatic.is_armed()
    assert not automatic.overview()["is_elsewhere"]


# ── A worker with the old settings ─────────────────────────────────────────


@pytest.mark.parametrize("name, value", [("DEMO_SITE", False), ("DEMO_RESET_MINUTES", 0)])
def test_the_web_process_turns_it_off_for_the_worker(
    armed, settings, monkeypatch, name, value  # noqa: F811
):
    """The worker has the settings of its start: it asks the database before each reload."""
    monkeypatch.setattr(automatic.connection, "close", lambda: None)
    request = queue(None)
    with monkeypatch.context() as web:
        web.setattr(settings, name, value)
        automatic.start_web()

    assert automatic.run() == "off"
    assert reload.run(*request) == "nothing to do"
    assert reload.last_reload().problem == Problem.ELSEWHERE


def test_the_web_process_starts_without_the_database(monkeypatch):
    closed = []

    def fail():
        raise OperationalError

    monkeypatch.setattr(automatic, "sync", fail)
    monkeypatch.setattr(automatic.connection, "close", lambda: closed.append(1))

    automatic.start_web()

    assert closed


def test_wsgi_calls_it(monkeypatch):
    calls = []
    monkeypatch.setattr(automatic, "start_web", lambda: calls.append(1))

    importlib.reload(importlib.import_module("clubcms.wsgi"))

    assert calls


def test_a_reload_that_nobody_asked_for_does_not_arm(armed, monkeypatch):  # noqa: F811
    """Somebody turns it off while the worker, with the old settings, is reloading."""
    monkeypatch.setattr(reload, "call_after_the_load", lambda stdout: schedules().delete())

    assert reload.run(*queue(None)) == State.DONE

    assert not schedules().exists()
