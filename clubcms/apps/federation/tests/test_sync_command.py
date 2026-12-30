"""``sync_federation --cleanup`` deletes only with --apply, and the worker still deletes."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.core.schedules import JOBS
from apps.factories import ExternalEventFactory
from apps.federation.models import ExternalEvent

pytestmark = pytest.mark.django_db


@pytest.fixture()
def events():
    old = ExternalEventFactory(start_date=timezone.now() - timedelta(days=100))
    recent = ExternalEventFactory(start_date=timezone.now() - timedelta(days=80))
    return old, recent


def run(*args):
    out = StringIO()
    call_command("sync_federation", *args, stdout=out, stderr=out)
    return out.getvalue()


def left():
    return set(ExternalEvent.objects.values_list("pk", flat=True))


@pytest.mark.parametrize("options", [[], ["--dry-run"], ["--apply", "--dry-run"]])
def test_the_cleanup_without_apply_only_counts(events, options):
    output = run("--cleanup", *options)

    assert left() == {event.pk for event in events}
    assert "would delete 1 partner event older than 90 days" in output
    assert "Nothing was changed" in output
    assert "--apply" in output


def test_the_cleanup_with_apply_deletes(events):
    old, recent = events

    output = run("--cleanup", "--apply")

    assert left() == {recent.pk}
    assert "Nothing was changed" not in output


def test_the_days_count_in_both_ways(events):
    assert "would delete 2 partner events older than 60 days" in run(
        "--cleanup", "--cleanup-days", "60"
    )
    run("--cleanup", "--cleanup-days", "60", "--apply")
    assert left() == set()


def test_the_scheduled_cleanup_still_deletes(events):
    """The worker calls the function, not the command."""
    import_string(JOBS["federation-cleanup"].func)()

    assert left() == {events[1].pk}
