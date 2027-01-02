"""
A job can end while the demo reloads: both lock the table of the results, and neither may stop
the other. Each test has the order of the steps written down, so nothing depends on luck.
"""

import time
from datetime import timedelta
from threading import Event
from uuid import uuid4

import pytest
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django_q.models import Success, Task

from apps.core.demo import wipe
from apps.factories import ClubUserFactory

DELETE = 'DELETE FROM "django_q_task"'


def _result(seconds_ago=0):
    stopped = timezone.now() - timedelta(seconds=seconds_ago)
    return Task(
        id=uuid4().hex, name="job", func="apps.x.y", started=stopped, stopped=stopped,
        success=True, attempt_count=1,
    )  # fmt: skip


@pytest.fixture(autouse=True)
def results(in_threads):
    """On the disk the oldest is the first, and the queue starts from the newest."""
    in_threads(lambda: Task.objects.bulk_create(_result(n) for n in reversed(range(20))))
    yield
    in_threads(Task.objects.all().delete)


def _until_somebody_waits():
    with connection.cursor() as cursor:
        for _ in range(500):
            cursor.execute("SELECT pg_stat_clear_snapshot()")
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
            if cursor.fetchone()[0]:
                return
            time.sleep(0.01)
    raise AssertionError("nobody waits")


def _wipe(before_the_delete=None):
    """The work of a reload on the tables. In the end the rows come back, for the other tests."""

    def step(execute, sql, params, many, context):
        if before_the_delete and sql.startswith(DELETE):
            before_the_delete()
        return execute(sql, params, many, context)

    with transaction.atomic(), connection.execute_wrapper(step):
        wipe.wipe_database()
        left = Task.objects.count()
        transaction.set_rollback(True)
    return left


def test_a_job_halfway_through_its_end(in_threads):
    """The queue locks the rows newest first, the delete takes them as they are on the disk."""
    halfway = Event()

    def end_of_a_job():
        with transaction.atomic():
            list(Success.objects.select_for_update()[:1])
            halfway.set()
            _until_somebody_waits()
            list(Success.objects.select_for_update())
            Success.objects.last().delete()  # as with more results than it keeps

    def reload():
        halfway.wait(10)
        return _wipe()

    assert in_threads(end_of_a_job, reload) == [None, 0]


def test_a_job_that_ends_just_before_the_delete(in_threads):
    """It writes its result, and the next one starts to lock from that new row."""
    about_to_delete = Event()

    def end_of_two_jobs():
        about_to_delete.wait(10)
        _result().save(force_insert=True)
        with transaction.atomic():
            return len(Success.objects.select_for_update())

    def reload():
        return _wipe(lambda: (about_to_delete.set(), _until_somebody_waits()))

    written, left = in_threads(end_of_two_jobs, reload)

    assert left == 0
    assert Task.objects.count() == written == 21, "it waited, and lost nothing"


def test_who_only_reads_does_not_wait(in_threads):
    browser, during, read = Client(), Event(), Event()
    pages = [reverse("maintenance_admin"), reverse("health-check")]

    def sign_in():
        user = ClubUserFactory(is_superuser=True, is_staff=True)
        browser.force_login(user)
        return user, [browser.get(page).status_code for page in pages]

    def visit():
        during.wait(10)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '1s'")
            return Success.objects.count(), [browser.get(page).status_code for page in pages]
        finally:
            read.set()

    [(user, before)] = in_threads(sign_in)
    try:
        seen, left = in_threads(visit, lambda: _wipe(lambda: (during.set(), read.wait(20))))
    finally:
        in_threads(lambda: (user.delete(), Session.objects.all().delete()))

    assert before == [200, 200]
    assert (seen, left) == ((20, [200, 200]), 0)
