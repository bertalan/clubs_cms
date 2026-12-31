"""The copies in the worker: when they start, what they remember and who is told."""

import logging
import os
import shutil
from datetime import datetime, timedelta

import psycopg
import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ, Schedule
from wagtail.models import ModelLogEntry

from apps.core import locks
from apps.core.backups import (
    alerts, cleaning, engine, installation, jobs, places, recovery_key,
)
from apps.core.backups.destinations import s3
from apps.core.backups.models import BackupRun, BackupSettings, Destination
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import backups_folder
from apps.core.schedules import JOBS
from apps.core.tests.backup_fixtures import (  # noqa: F401
    FILES, RECOVERY_KEY, close, home, out_of_reach, quick_dump, service, site,
)
from apps.core.tests.fake_s3 import BUCKET, KEY_ID, REGION, SECRET
from apps.core.tests.test_backup_restore import another_server
from apps.factories import ClubUserFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("site", "quick_dump")]

State, Frequency = BackupRun.State, BackupSettings.Frequency
NEW_KEY = RECOVERY_KEY[::-1]


@pytest.fixture()
def admins():
    ClubUserFactory(username="nobody", is_superuser=True, is_active=False)
    ClubUserFactory(username="staff", is_staff=True)
    ClubUserFactory(username="silent", is_superuser=True, email="")
    return ClubUserFactory(
        username="owner", email="owner@example.com", is_superuser=True, is_staff=True
    )


@pytest.fixture()
def in_the_cloud(service, monkeypatch):  # noqa: F811
    """The settings of a site that sends its copies to the fake service."""
    monkeypatch.setattr(s3.time, "sleep", lambda seconds: None)
    settings = BackupSettings.load()
    settings.destination = Destination.S3
    settings.s3_endpoint, settings.s3_region = service.endpoint, REGION
    settings.s3_bucket, settings.s3_folder = BUCKET, "club"
    settings.s3_key_id, settings.s3_secret = KEY_ID, SECRET
    settings.recovery_key = recovery_key.show(RECOVERY_KEY)
    settings.save()
    return settings


def copy(user=None):
    """Ask for a copy and let the worker make it."""
    run = jobs.start(user)
    jobs.run(run.pk)
    OrmQ.objects.all().delete()
    run.refresh_from_db()
    return run


def change(**values):
    BackupSettings.load()
    BackupSettings.objects.update(**values)


def fail(monkeypatch, error=None):
    def make_copy(*args, **options):
        raise error or BackupError(Problem.UNREACHABLE, "ConnectError")

    monkeypatch.setattr(engine, "make_copy", make_copy)


# ── One copy at a time ─────────────────────────────────────────────────────


def test_a_copy_goes_through_the_worker(admins):
    run = jobs.start(admins)

    (job,) = OrmQ.objects.all()
    assert (job.task["func"], job.task["args"]) == ("apps.core.backups.jobs.run", (run.pk,))
    assert job.task["timeout"] == jobs.JOB_SECONDS
    assert (run.state, run.by_hand, run.destination) == (State.WAITING, True, "local")
    with pytest.raises(jobs.AlreadyRunning):
        jobs.start(admins)

    assert jobs.run(run.pk) == State.DONE

    run.refresh_from_db()
    assert run.is_good and run.files == len(FILES) and run.problem == ""
    assert run.size == 12000 + sum(map(len, FILES.values())) > run.sent > 0
    assert places.local_store().copies() == [run.copy_id]
    assert BackupRun.objects.count() == 1


def test_a_job_delivered_twice_works_once():
    run = copy()

    assert jobs.run(run.pk) == "nothing to do"
    assert places.local_store().copies() == [run.copy_id]


def test_nothing_starts_while_another_process_works():
    run = jobs.start()
    half = "copies/20260101T000000Z-abcdef/database.dump"
    places.local_store().put(half, [b"half"], 4)
    work = backups_folder() / f"work-{installation.name()}-abc"
    work.mkdir()
    options = connection.get_connection_params()
    names = ("host", "port", "user", "password", "dbname")
    with psycopg.connect(**{name: options[name] for name in names}, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", [locks.BACKUP_RUN])

        assert jobs.run(run.pk) == "nothing to do"
        assert jobs.check() == "nothing to do"
        assert half in places.local_store().sizes() and work.exists()  # of the other one
        BackupRun.objects.all().delete()
        with pytest.raises(jobs.AlreadyRunning):
            jobs.start()


def test_an_old_request_is_dropped(admins, mailoutbox):
    run = jobs.start()
    BackupRun.objects.update(created_at=timezone.now() - timedelta(hours=2))

    jobs.run(run.pk)

    run.refresh_from_db()
    assert (run.state, run.problem) == (State.FAILED, Problem.LATE)
    assert len(mailoutbox) == 1
    assert not places.local_store().copies()


def test_what_a_killed_copy_left_goes_away_with_the_next_one():
    """Half a database, not encrypted, would stay on the disk for ever."""

    def killed(folder):
        yield b"x"
        (partial,) = folder.rglob("*.partial")
        shutil.copy(partial, partial.with_name(f"left.{partial.name}"))

    left = []
    for store in (places.local_store(), places.safety_store()):
        folder = store.destination.folder
        store.put("copies/20260101T000000Z-abcdef/database.dump", killed(folder), 1)
        left += folder.rglob("left.*")
    assert len(left) == 2

    copy()

    assert not any(path.exists() for path in left)


def test_a_copy_and_a_check_share_the_time_of_their_job(monkeypatch):
    """The worker kills a job that is too long, so together they must end before."""
    times = []

    class Spy(jobs.Deadline):
        def __init__(self, seconds=None):
            times.append(seconds)
            super().__init__(seconds)

    copy()
    change(last_check=timezone.now() - timedelta(days=8))
    monkeypatch.setattr(jobs, "Deadline", Spy)
    copy()

    assert BackupSettings.load().last_check > timezone.now() - timedelta(minutes=5)
    assert 0 < sum(times) < jobs.JOB_SECONDS


@pytest.mark.parametrize("state", BackupRun.ACTIVE)
def test_after_a_dead_worker_it_can_start_again(admins, mailoutbox, state):
    run = jobs.start()
    OrmQ.objects.all().delete()
    BackupRun.objects.update(state=state)

    jobs.nightly()

    run.refresh_from_db()
    assert (run.state, run.problem) == (State.FAILED, Problem.STOPPED)
    assert len(mailoutbox) == 1
    assert BackupRun.objects.filter(state=State.WAITING).count() == 1


def test_a_job_that_is_too_slow_says_so_and_stops(admins, monkeypatch):
    fail(monkeypatch, SystemExit())
    run = jobs.start()

    with pytest.raises(SystemExit):
        jobs.run(run.pk)

    run.refresh_from_db()
    assert (run.state, run.problem, run.detail) == (State.FAILED, Problem.OTHER, "SystemExit")


# ── When ───────────────────────────────────────────────────────────────────


def test_the_job_of_every_night_is_in_the_list():
    assert JOBS["site-backup"].func == "apps.core.backups.jobs.nightly"


@pytest.mark.parametrize(
    ("frequency", "last", "due"),
    [
        (Frequency.OFF, None, False),
        (Frequency.WEEKLY, None, True),
        (Frequency.DAILY, (2026, 12, 29), True),
        (Frequency.DAILY, (2026, 12, 30), False),
        (Frequency.WEEKLY, (2026, 12, 28), False),  # Monday
        (Frequency.WEEKLY, (2026, 12, 27), True),
        (Frequency.WEEKLY, (2025, 12, 30), True),  # the same number, another year
        (Frequency.MONTHLY, (2026, 12, 1), False),
        (Frequency.MONTHLY, (2026, 11, 30), True),
        (Frequency.MONTHLY, (2025, 12, 30), True),
    ],
)
def test_a_copy_is_due_once_in_each_period(monkeypatch, frequency, last, due):
    zone = timezone.get_current_timezone()
    monkeypatch.setattr(jobs.timezone, "now", lambda: datetime(2026, 12, 30, 2, tzinfo=zone))
    change(frequency=frequency)
    if last:
        BackupRun.objects.create(
            state=State.DONE, destination="local", created_at=datetime(*last, 12, tzinfo=zone),
            checked_at=timezone.now(), installation=installation.name(),
        )

    assert jobs.copy_is_due(BackupSettings.load()) is due


def test_a_failed_copy_is_due_again_the_next_night(monkeypatch):
    with monkeypatch.context() as patch:
        fail(patch)
        copy()

    jobs.nightly()

    assert OrmQ.objects.get().task["func"] == "apps.core.backups.jobs.run"


def test_a_demo_site_makes_no_copy_by_itself_and_tells_nobody(
    settings, admins, monkeypatch, mailoutbox
):
    """The copies would keep what the visitors wrote, and the site sends no emails."""
    settings.DEMO_SITE = True
    long_ago = timezone.now() - timedelta(days=90)
    change(active_since=long_ago)

    jobs.nightly()

    assert not OrmQ.objects.exists() and not BackupRun.objects.exists()
    assert not alerts.is_overdue(BackupSettings.load())

    fail(monkeypatch)
    assert copy().state == State.FAILED  # by hand
    assert mailoutbox == []


# ── Who is told ────────────────────────────────────────────────────────────


def test_one_email_for_a_series_of_failures_and_one_at_the_end(admins, monkeypatch, mailoutbox):
    copy()
    with monkeypatch.context() as patch:
        fail(patch)
        for _night in range(3):
            assert copy().state == State.FAILED

    (failure,) = mailoutbox
    assert failure.to == ["owner@example.com"]
    assert str(Problem.UNREACHABLE.label) in failure.body
    assert "The last good copy is of" in failure.body
    assert "/admin/backups/" in failure.body
    assert BackupSettings.load().failing_since

    copy()
    copy()

    assert len(mailoutbox) == 2
    assert "works again" in mailoutbox[1].subject
    assert BackupSettings.load().failing_since is None


def test_a_failure_that_nobody_was_told_is_told_later(monkeypatch, mailoutbox):
    fail(monkeypatch)
    copy()  # there is no administrator yet
    ClubUserFactory(is_superuser=True, email="new@example.com")

    copy()

    assert [message.to for message in mailoutbox] == [["new@example.com"]]


def test_the_keys_are_in_no_log_email_or_row(in_the_cloud, admins, service, caplog, mailoutbox):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    copy()
    change(s3_secret="another-secret-key-of-the-club")
    assert copy().problem == Problem.REFUSED

    key = recovery_key.show(RECOVERY_KEY)
    rows = [str(vars(row)) for row in BackupRun.objects.all()] + [str(vars(BackupSettings.load()))]
    rows += [str(vars(row)) for row in ModelLogEntry.objects.all()]
    with connection.cursor() as cursor:
        cursor.execute("SELECT t::text FROM core_backupsettings t")
        rows += [row[0] for row in cursor.fetchall()]
    texts = [caplog.text, *rows, *(message.body for message in mailoutbox)]
    texts += [path for _method, path in service.requests]
    for secret in (SECRET, "another-secret-key-of-the-club", key, key[-9:], RECOVERY_KEY.hex()):
        assert not [text for text in texts if secret in text]


def test_what_the_service_says_is_not_repeated(in_the_cloud, service, caplog):  # noqa: F811
    service.answer_once(403, "AccessDenied")

    run = copy()

    assert (run.problem, run.detail) == (Problem.NOT_ALLOWED, "HTTP 403 AccessDenied")
    assert "private text" not in caplog.text


def test_a_key_that_the_server_cannot_read(in_the_cloud, settings):
    settings.SECRET_KEY = "another key of the server, after a move to a new machine"

    assert copy().problem == Problem.KEYS


@pytest.mark.parametrize("frequency", [f for f in Frequency if f != Frequency.OFF])
def test_a_copy_that_is_late_is_noticed(frequency):
    change(frequency=frequency, active_since=timezone.now() - timedelta(days=100))
    assert alerts.is_overdue(BackupSettings.load())

    run = copy()
    assert not alerts.is_overdue(BackupSettings.load())

    wait = alerts.LONGEST_WAIT[frequency]
    BackupRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - wait - timedelta(hours=1))
    assert alerts.is_overdue(BackupSettings.load())
    change(frequency=Frequency.OFF)
    assert not alerts.is_overdue(BackupSettings.load())


def test_a_worker_that_does_not_run_is_noticed():
    Schedule.objects.update(next_run=timezone.now() + timedelta(minutes=5))
    assert not alerts.worker_is_silent()

    Schedule.objects.filter(name="notification-queue").update(
        next_run=timezone.now() - timedelta(hours=1)
    )
    assert alerts.worker_is_silent()


# ── The old copies ─────────────────────────────────────────────────────────


def test_the_oldest_copies_go_away_and_the_list_says_it():
    change(keep=2)
    runs = [copy() for _number in range(4)]

    good = [run.pk for run in BackupRun.objects.all() if run.is_good]
    assert good == [runs[3].pk, runs[2].pk]
    assert set(places.local_store().copies()) == {runs[3].copy_id, runs[2].copy_id}
    assert BackupRun.objects.exclude(deleted_at=None).count() == 2


def test_a_service_that_does_not_delete_is_only_a_warning(in_the_cloud, service, admins, mailoutbox):  # noqa: F811
    change(keep=2)
    copy(), copy()
    service.answer_once(403, "AccessDenied", method="DELETE")

    run = copy()

    assert run.is_good and run.problem == Problem.NOT_ALLOWED
    assert mailoutbox == []
    assert copy().problem == ""
    assert len(places.current_store(BackupSettings.load()).copies()) == 2


@pytest.fixture()
def two_copies(home):  # noqa: F811
    """The first one has a photo that only it needs. With the next copy both may still stay."""
    change(keep=5)
    photo = home / "media/number.txt"
    photo.write_text("one")
    first = copy()
    photo.write_text("two")
    return first, copy()


@pytest.mark.parametrize("closed", ["copies/{}", "copies", "files/{}"])
def test_nothing_is_deleted_when_the_site_cannot_read_all_the_copies(close, home, two_copies, closed):  # noqa: F811
    """The rotation cannot see which files a closed copy needs."""
    first, second = two_copies
    store = places.local_store()
    folder = store.destination.folder / store.folder
    before = {path for path in folder.rglob("*") if path.is_file()}
    name = first.copy_id if closed.startswith("copies") else number_of(store, first)[:2]

    close(folder / closed.format(name))
    problem = None
    try:
        cleaning.delete_old(store, second.copy_id, 5)
    except BackupError as error:
        problem = error.problem
    if os.geteuid() == 65534:
        os.seteuid(0)
    (folder / closed.format(name)).chmod(0o700)

    assert before == {path for path in folder.rglob("*") if path.is_file()}
    assert engine.check_copy(store, first.copy_id) == set()
    assert problem == Problem.OWNER


def test_the_page_says_why_the_old_copies_are_still_there(close, home, two_copies, client, admins):  # noqa: F811
    first, _second = two_copies
    store = places.local_store()

    close(store.destination.folder / store.folder / "copies" / first.copy_id)
    run = copy()

    assert run.is_good and (run.problem, run.detail) == (Problem.OWNER, "EACCES")
    first.refresh_from_db()
    assert first.is_good
    client.force_login(admins)
    html = " ".join(client.get(reverse("backups")).content.decode().split())
    assert f"The old copies could not be deleted. {Problem.OWNER.label}" in html


def test_a_copy_moved_away_behind_a_link_keeps_its_files(home, two_copies):  # noqa: F811
    """The list does not follow a link, so the rotation would not see that copy either."""
    first, _second = two_copies
    store = places.local_store()
    folder = store.destination.folder / store.folder / "copies" / first.copy_id
    folder.rename(home / "elsewhere")
    folder.symlink_to(home / "elsewhere")

    run = copy()

    assert run.is_good and (run.problem, run.detail) == (Problem.OTHER, "a linked folder")
    assert b"".join(store.get(store.file_name(number_of(store, first)))) == b"one"


def number_of(store, run):
    """The checksum of the file that is different in each copy."""
    files = store.manifest(run.copy_id).files
    return next(file.sha256 for file in files if file.path == "number.txt")


def test_the_copies_of_an_earlier_key_go_when_there_are_enough_new_ones(in_the_cloud, service):  # noqa: F811
    change(keep=2)
    old = copy()
    folder = f"club/{old.key_name}/{old.installation}/"
    settings = BackupSettings.load()
    settings.recovery_key = recovery_key.show(NEW_KEY)
    settings.save()

    copy()
    assert [name for name in service.files if name.startswith(folder)]
    copy()

    assert not [name for name in service.files if name.startswith(folder)]
    old.refresh_from_db()
    assert old.deleted_at


def test_the_copies_on_the_server_go_when_there_are_enough_in_the_cloud(service, request):  # noqa: F811
    first = copy()
    request.getfixturevalue("in_the_cloud")
    change(keep=2)

    copy()
    assert places.local_store().copies() == [first.copy_id]
    copy()
    assert places.local_store().copies() == []


def test_the_copies_before_a_restore_do_not_go_with_the_ones_of_the_server(service, request):  # noqa: F811
    """Somebody linked the two folders: here the site cannot tell which copy is of which."""
    copy()
    site_folder = backups_folder() / "site"
    (backups_folder() / "before-restore").symlink_to(site_folder)
    engine.make_copy(places.safety_store())
    before = places.local_store().copies()
    assert len(before) == 2
    request.getfixturevalue("in_the_cloud")
    change(keep=1)

    run = copy()

    assert run.is_good and run.problem == Problem.OTHER
    assert places.local_store().copies() == before


def test_the_copies_in_the_cloud_stay_when_the_new_ones_are_on_the_server(in_the_cloud, service):  # noqa: F811
    copy()
    before = set(service.files)
    change(destination=Destination.LOCAL, keep=2)

    copy(), copy(), copy()

    assert set(service.files) == before


def test_a_restored_site_does_nothing_by_itself(admins, mailoutbox):
    copy()
    waiting = jobs.start()
    OrmQ.objects.all().delete()
    before = (places.local_store().copies(), BackupRun.objects.count())
    change(last_check=None, active_since=timezone.now() - timedelta(days=90))
    BackupRun.objects.filter(state=State.DONE).update(created_at=timezone.now() - timedelta(days=90))

    installation.pause()

    with pytest.raises(jobs.Paused):
        jobs.start(admins)
    jobs.nightly()
    assert jobs.run(waiting.pk) == jobs.check() == "nothing to do"
    assert not alerts.is_overdue(BackupSettings.load())
    assert (places.local_store().copies(), BackupRun.objects.count()) == before
    assert not OrmQ.objects.exists() and mailoutbox == []

    installation.end_pause()
    waiting.delete()
    assert copy().is_good


@pytest.mark.parametrize("out_of_reach", ["folder"], indirect=True)
def test_a_folder_of_another_user_is_told_like_a_failed_copy(
    out_of_reach, admins, mailoutbox, monkeypatch  # noqa: F811
):
    change(frequency="off")
    jobs.nightly()
    assert not BackupRun.objects.exists() and mailoutbox == []

    change(frequency="weekly")
    BackupRun.objects.create(
        state=State.DONE, destination="local", installation="site-00112233aabb", copy_id="good",
    )
    jobs.nightly(), jobs.nightly()

    failed = BackupRun.objects.filter(state=State.FAILED)
    assert [run.problem for run in failed] == [Problem.OWNER] * 2
    assert all(run.finished_at for run in failed)
    assert not OrmQ.objects.exists()
    assert len(mailoutbox) == 1
    assert "a command typed as root" in mailoutbox[0].body
    assert "The last good copy is of" in mailoutbox[0].body

    out_of_reach()
    monkeypatch.setattr(installation, "name", lambda: "site-00112233aabb")
    jobs.nightly()
    assert jobs.run(BackupRun.objects.get(state=State.WAITING).pk) == State.DONE
    assert len(mailoutbox) == 2 and "works again" in mailoutbox[1].subject


# ── Two sites with the same keys ───────────────────────────────────────────


@pytest.fixture()
def test_server(in_the_cloud, service, settings, tmp_path):  # noqa: F811
    """
    A server made from a copy of the real site: the same database, so the same keys and the
    same bucket. Return what the real site has at the service.
    """
    change(keep=2)
    copy(), copy()
    server = another_server(settings, tmp_path)
    (server / "media").mkdir(parents=True)
    (server / "media/test.jpg").write_bytes(b"test")
    return dict(service.files)


@pytest.mark.parametrize("key", [RECOVERY_KEY, NEW_KEY], ids=["same key", "new key"])
def test_a_test_server_never_deletes_the_copies_of_the_real_site(test_server, service, key):  # noqa: F811
    real = list(BackupRun.objects.all())
    settings = BackupSettings.load()
    settings.recovery_key = recovery_key.show(key)
    settings.save()

    runs = [copy() for _number in range(4)]

    assert test_server.items() <= service.files.items()
    for run in real:
        run.refresh_from_db()
        assert run.deleted_at is None
    # Its own ones go away as always.
    left = places.current_store(BackupSettings.load()).copies()
    assert left == [runs[3].copy_id, runs[2].copy_id]


def test_a_test_server_does_not_check_the_copies_of_the_real_site(test_server):
    change(last_check=None)

    assert jobs.check() == "nothing to do"


# ── The weekly check ───────────────────────────────────────────────────────


def test_every_week_one_copy_is_read_again():
    copy(), copy()
    BackupRun.objects.update(checked_at=timezone.now() - timedelta(days=20))
    oldest = BackupRun.objects.last()
    change(last_check=timezone.now() - timedelta(days=8))

    jobs.nightly()

    assert OrmQ.objects.get().task["func"] == "apps.core.backups.jobs.check"
    assert jobs.check() == "good"
    oldest.refresh_from_db()
    assert oldest.checked_at > timezone.now() - timedelta(minutes=5)
    assert jobs.check() == "nothing to do"


def test_a_damaged_file_is_told_and_sent_again(admins, mailoutbox):
    run = copy()
    change(last_check=None)
    store = places.local_store()
    name = max(store.sizes("files/"), key=lambda name: store.sizes()[name])
    path = store.destination.folder / store.folder / name
    path.write_bytes(path.read_bytes()[:-1] + b"?")

    assert jobs.check() == Problem.DAMAGED

    run.refresh_from_db()
    assert not run.is_good
    assert BackupSettings.load().damaged_files == [name]
    assert len(mailoutbox) == 1

    assert copy().is_good
    assert BackupSettings.load().damaged_files == []
    assert len(mailoutbox) == 2
    # The earlier copy has the same file, so it is good again, and the next check sees it.
    change(last_check=None)
    BackupRun.objects.filter(pk=run.pk).update(checked_at=timezone.now() - timedelta(days=30))
    assert jobs.check() == "good"
    run.refresh_from_db()
    assert run.is_good


def test_a_service_that_does_not_answer_is_not_a_damaged_copy(in_the_cloud, service, admins, mailoutbox):  # noqa: F811
    run = copy()
    change(last_check=None)
    for _attempt in range(4):
        service.answer_once(503, "SlowDown")

    assert jobs.check() == "no answer"

    run.refresh_from_db()
    assert run.is_good and mailoutbox == []
    assert BackupSettings.load().last_check is None
