"""
Replace the whole site with new demo data: the button of the admin and ``reload_demo``.

Everything that changes the database is one transaction. Until it ends the visitors see
the old site, and if it fails PostgreSQL keeps exactly that site. Restoring the backup
instead would take the site offline, lose what was written after the copy, and could fail
as well. The backup is for who changes their mind after a reload that worked.

The steps are notes in the audit log of Wagtail (Reports > Site history), which outlives
the reload and needs no table of its own.
"""

import gzip
import logging
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.color import no_style
from django.db import DatabaseError, connection, models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django_q.models import OrmQ
from django_q.tasks import async_task
from wagtail.log_actions import log
from wagtail.models import ModelLogEntry, Page, Site

from apps.core.demo import automatic, wipe
from apps.core.demo.loader import DemoLoader
from apps.core.mail import email_superusers
from apps.members.models import ClubUser

logger = logging.getLogger(__name__)

ACTION = wipe.NOTES
LANGUAGES = ("en", "it")  # the first one is the main language of the site
FOLDER = "clubcms-demo-reload-"  # of the files that a reload needs for some seconds

# A request that waited longer is dropped: the site may have changed in the meantime.
MAX_WAIT = timedelta(hours=1)
JOB_SECONDS = 30 * 60
KEPT_BACKUPS = 3

# PostgreSQL advisory locks. Any numbers that nothing else in the database uses.
START_LOCK = 7204101
RUN_LOCK = 7204102


class State(models.TextChoices):
    QUEUED = "queued", _("Waiting for the background worker")
    BACKUP = "backup", _("Saving a copy of the database")
    LOADING = "loading", _("Loading the demo data")
    DONE = "done", _("Finished: the site has new demo data")
    FAILED = "failed", _("Not completed")


class Problem(models.TextChoices):
    OFF = "off", _("The demo mode of the site is off, so nothing was changed.")
    LATE = "late", _(
        "The background worker did not start within an hour, so nothing was "
        "changed. Check that it is running, then try again."
    )
    PAYMENTS = "payments", _(
        "The site has live payments switched on, or their keys, so nothing was changed. A "
        "demo takes only test payments: switch the live ones off and delete their keys in "
        "the Payment settings, then try again."
    )
    ELSEWHERE = "elsewhere", _(
        "Nobody asked for this reload on the site with its present address and settings, so "
        "nothing was changed."
    )
    BACKUP = "backup", _("The copy of the database failed, so nothing was changed.")
    LOAD = "load", _("The load failed. The site is the same as before.")
    STOPPED = "stopped", _("The work was interrupted. The site is the same as before.")


class AlreadyRunning(Exception):
    """A reload is waiting or running."""


class BackupError(Exception):
    """There is no complete copy of the database."""


@dataclass(frozen=True)
class Status:
    state: State
    since: datetime
    data: dict

    @property
    def is_active(self):
        return self.state in (State.QUEUED, State.BACKUP, State.LOADING)

    @property
    def problem(self):
        return Problem(self.data["problem"]) if "problem" in self.data else None


# ── State ──────────────────────────────────────────────────────────────────


def _note(run, state, user=None, **data):
    # Deleting the home page deletes the site too, but the notes stay.
    site = Site.objects.order_by("-is_default_site").first() or Site(pk=0, hostname="-")
    data = {"state": state.value, "address": automatic.address(), **data}
    log(site, ACTION, user=user, uuid=run, data=data)


def _last_note():
    return ModelLogEntry.objects.filter(action=ACTION).order_by("-timestamp", "-pk").first()


def _status(note, **data):
    data = {**note.data, **data}
    return Status(State(data["state"]), note.timestamp, data)


def _is_locked(lock):
    """Whether another process holds the lock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            " AND classid = 0 AND objid = %s AND granted AND pid <> pg_backend_pid())",
            [lock],
        )
        return cursor.fetchone()[0]


def _is_alive(note):
    if _is_locked(RUN_LOCK):
        return True
    # A slow job leaves the queue before its end, but then it holds the lock.
    return note.data["state"] == State.QUEUED and any(
        job.task_id() == note.data["job"] for job in OrmQ.objects.all()
    )


def _last_done():
    notes = ModelLogEntry.objects.filter(action=ACTION, data__state=State.DONE.value)
    return notes.order_by("-timestamp").first()


def last_complete():
    """When the last reload that worked ended, or None."""
    note = _last_done()
    return note and note.timestamp


def last_address():
    """The site of the last reload that worked: empty if it did not write it, or None."""
    note = _last_done()
    return note and note.data.get("address", "")


def is_running():
    return _is_locked(RUN_LOCK)


def last_reload():
    """The last reload, or None. One whose worker died counts as failed."""
    note = _last_note()
    while note:
        status = _status(note)
        if not status.is_active or _is_alive(note):
            return status
        newer = _last_note()
        if newer == note:
            return _status(note, state=State.FAILED, problem=Problem.STOPPED)
        note = newer  # it went on between the two questions
    return None


@contextmanager
def _starting():
    """One start at a time: the others wait here, then see the note of the first."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [START_LOCK])
        yield


@contextmanager
def _running():
    """
    Whether this process may work: False while another one does.

    PostgreSQL gives the lock back also when the process is killed.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [RUN_LOCK])
        mine = cursor.fetchone()[0]
    try:
        yield mine
    finally:
        if mine:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [RUN_LOCK])
            except DatabaseError:
                connection.close()


# ── Starting ───────────────────────────────────────────────────────────────


def start(user):
    """
    Queue a reload for the worker. Raises ``AlreadyRunning``.

    With a user, who typed the name of the site, it also turns on the automatic reload.
    """
    with _starting():
        last = last_reload()
        if _is_locked(RUN_LOCK) or (last and last.is_active):
            raise AlreadyRunning
        run_id = str(uuid4())
        job = async_task(
            "apps.core.demo.reload.run",
            run_id,
            task_name="reload-demo",
            timeout=JOB_SECONDS,
            ack_failure=True,
        )
        _note(run_id, State.QUEUED, user=user, job=job)


def run(run_id):
    """
    The job of the worker. Returns the last state.

    The queue delivers a slow job again after ``Q_CLUSTER["retry"]``, and a restored
    backup still has the job in the queue. So a request works only once, and the note
    that it began is written before the backup.
    """
    with _running() as mine:
        request = _claim(run_id) if mine else None
        if not request:
            return "nothing to do"
        return _reload(run_id, StringIO(), no_style(), by_hand=request.user_id is not None)


def _claim(run_id):
    """The note of the request, or None if there is nothing to do."""
    with _starting():
        note = _last_note()
        if note is None or str(note.uuid) != run_id or note.data["state"] != State.QUEUED:
            return None
        problem = _refusal()
        if not problem and note.timestamp < timezone.now() - MAX_WAIT:
            problem = Problem.LATE
        # The database can be a copy, and the queue is in it. Without a user the schedule
        # asked, and by now somebody can have turned it off.
        is_here = note.data.get("address") == automatic.address()
        if not problem and not (is_here and (note.user_id or automatic.is_armed())):
            problem = Problem.ELSEWHERE
        if problem:
            _note(run_id, State.FAILED, problem=problem.value)
            return None
        _note(run_id, _first_step())
        return note


def _refusal():
    if not settings.DEMO_SITE:
        return Problem.OFF
    return Problem.PAYMENTS if automatic.live_payments() else None


def _first_step():
    """No copy once the site reloads itself: it would keep what the visitors wrote."""
    return State.LOADING if automatic.is_armed() else State.BACKUP


def run_now(stdout, style):
    """The same work in this process, for the command. Raises ``AlreadyRunning``."""
    run_id = str(uuid4())
    with _running() as mine:
        with _starting():
            last = last_reload()
            if not mine or (last and last.is_active):
                raise AlreadyRunning
            if problem := _refusal():
                _note(run_id, State.FAILED, problem=problem.value)
                return State.FAILED
            _note(run_id, _first_step())
        return _reload(run_id, stdout, style)


# ── The work ───────────────────────────────────────────────────────────────


def _reload(run_id, stdout, style, by_hand=False):
    problem, details, new_files = Problem.LOAD, {}, []
    try:
        if _last_note().data["state"] == State.BACKUP:
            problem = Problem.BACKUP
            details["backup"] = backup_database().name
            problem = Problem.LOAD
            _note(run_id, State.LOADING, **details)
        _delete_old_folders()
        with tempfile.TemporaryDirectory(prefix=FOLDER) as folder:
            call_command("build_demo_db", output_dir=folder, stdout=stdout)
            files = [Path(folder) / f"demo_{language}.sqlite3" for language in LANGUAGES]
            with transaction.atomic():
                wipe.wipe_database()
                wiped_at = time.time()
                for file in files:
                    loader = DemoLoader(file, stdout, style)
                    loader.new_files = new_files
                    if not loader.load(primary=file == files[0]):
                        raise RuntimeError(f"No home page in {file.name}")
                call_after_the_load(stdout)
                done = {**details, **_result(loader)}
                _note(run_id, State.DONE, **done)
                if by_hand:
                    automatic.arm()
        # After the commit, because a file does not come back with a rollback.
        if left := _delete_files(wiped_at):
            is_new = not _files_left_before(run_id)
            _note(run_id, State.DONE, **done, files_left=left)
            if is_new:
                email_superusers(_email_about_files)
        if "backup" not in details:
            for copy in (Path(settings.PRIVATE_MEDIA_ROOT) / wipe.BACKUPS).glob("demo_reload_*"):
                copy.unlink()
    except BaseException as error:
        logger.exception("Reload of the demo data: %s", problem.name)
        # After the commit only the work on the files can fail.
        if _last_note().data["state"] != State.DONE:
            for file in new_files:
                file.storage.delete(file.name)
            # Without the text: an error of the database can quote personal data.
            _note(
                run_id,
                State.FAILED,
                problem=problem.value,
                error=type(error).__name__,
                **details,
            )
        if not isinstance(error, Exception):
            raise  # the worker ends a job that is too slow with SystemExit
    state = _last_note().data["state"]
    if state == State.DONE:
        cache.clear()
    return state


def _delete_old_folders():
    """A reload that was killed leaves its folder. Another site can be using a new one."""
    for folder in Path(tempfile.gettempdir()).glob(f"{FOLDER}*"):
        with suppress(OSError):
            if folder.stat().st_mtime < time.time() - 86400:
                shutil.rmtree(folder)


def _delete_files(wiped_at):
    """Return how many files of the visitors are still there, or True if nobody knows."""
    try:
        left = wipe.wipe_files(before=wiped_at)
    except Exception:
        logger.exception("Reload of the demo data: the files were not deleted")
        return True
    if left:
        logger.error("Reload of the demo data: %s files not deleted", left)
    return left


def _files_left_before(run_id):
    """Whether the previous reload has already told about its files."""
    notes = ModelLogEntry.objects.filter(action=ACTION, data__state=State.DONE.value)
    last = notes.exclude(uuid=run_id).order_by("-timestamp", "-pk").first()
    return bool(last and last.data.get("files_left"))


def _email_about_files():
    site = settings.WAGTAILADMIN_BASE_URL.rstrip("/")
    text = [
        gettext(
            "The demo site has new data, but some files that visitors sent are still on "
            "the disk of the server: the site could not delete them."
        ),
        gettext(
            "Every reload tries again. If this goes on, look at the log of the background "
            "worker and at the permissions of the media folders. You will not get this "
            "email again while the problem stays: see the home page of the admin."
        ),
        f"{site}{reverse('reload_demo')}",
    ]
    subject = gettext("The demo site could not delete some files")
    return f"[{site.split('://')[-1]}] {subject}", "\n\n".join(text)


def call_after_the_load(stdout):
    """What a new site needs."""
    for command in (
        "configure_sites",
        "restrict_translations",  # only a check: it lists nothing
        "rebuild_references_index",
        "update_index",
    ):
        call_command(command, stdout=stdout, stderr=stdout)


def _result(loader):
    return {
        "pages": Page.objects.filter(depth__gt=1).count(),
        "members": ClubUser.objects.filter(
            username__startswith="demo_", is_superuser=False
        ).count(),
        "photos": len(loader.images),
    }


def backup_database():
    """
    Save a compressed copy of the database and return its path.

    In PRIVATE_MEDIA_ROOT, because the worker can write there, also in Docker, and the
    web server never serves it. Only the last copies made here stay.
    """
    database = connection.settings_dict
    folder = Path(settings.PRIVATE_MEDIA_ROOT) / wipe.BACKUPS
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for unfinished in folder.glob("demo_reload_*.partial"):  # of a killed worker
        unfinished.unlink()
    path = folder / f"demo_reload_{timezone.localtime():%Y%m%d_%H%M%S}.sql.gz"
    partial = path.with_suffix(".partial")
    command = [
        "pg_dump",
        "--no-password",
        f"--host={database['HOST']}",
        f"--port={database['PORT']}",
        f"--username={database['USER']}",
        f"--dbname={database['NAME']}",
    ]
    env = {**os.environ, "PGPASSWORD": database["PASSWORD"]}
    try:
        # Personal data: only the user of the site reads the file.
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with (
            open(descriptor, "wb") as raw,
            gzip.open(raw, "wb", compresslevel=6) as copy,
            tempfile.TemporaryFile() as errors,
            subprocess.Popen(
                command, env=env, stdout=subprocess.PIPE, stderr=errors
            ) as process,
        ):
            shutil.copyfileobj(process.stdout, copy)
            process.stdout.close()
            if process.wait() != 0:
                errors.seek(0)
                raise BackupError(errors.read(2000).decode(errors="replace"))
        with gzip.open(partial) as copy:
            end = b""
            while block := copy.read(1024 * 1024):
                end = (end + block)[-1000:]
        # pg_dump writes it only at the end of a finished copy.
        if b"PostgreSQL database dump complete" not in end:
            raise BackupError("The copy is not complete")
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)

    for old in sorted(folder.glob("demo_reload_*.sql.gz"))[:-KEPT_BACKUPS]:
        old.unlink()
    return path
