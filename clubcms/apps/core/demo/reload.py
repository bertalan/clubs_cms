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
from contextlib import contextmanager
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
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_q.models import OrmQ
from django_q.tasks import async_task
from wagtail.log_actions import log
from wagtail.models import ModelLogEntry, Page, Site

from apps.core.demo.loader import DemoLoader
from apps.members.models import ClubUser

logger = logging.getLogger(__name__)

ACTION = "demo.reload"
LANGUAGES = ("en", "it")  # the first one is the main language of the site

# A request that waited longer is dropped: the site may have changed in the meantime.
MAX_WAIT = timedelta(hours=1)
PHOTO_SECONDS = 5 * 60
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
    log(site, ACTION, user=user, uuid=run, data={"state": state.value, **data})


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
    """Queue a reload for the worker. Raises ``AlreadyRunning``."""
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
        if not mine or not _claim(run_id):
            return "nothing to do"
        return _reload(run_id, StringIO(), no_style())


def _claim(run_id):
    with _starting():
        note = _last_note()
        if note is None or str(note.uuid) != run_id or note.data["state"] != State.QUEUED:
            return False
        problem = None
        if not settings.DEMO_SITE:
            problem = Problem.OFF
        elif note.timestamp < timezone.now() - MAX_WAIT:
            problem = Problem.LATE
        if problem:
            _note(run_id, State.FAILED, problem=problem.value)
            return False
        _note(run_id, State.BACKUP)
        return True


def run_now(stdout, style):
    """The same work in this process, for the command. Raises ``AlreadyRunning``."""
    run_id = str(uuid4())
    with _running() as mine:
        with _starting():
            last = last_reload()
            if not mine or (last and last.is_active):
                raise AlreadyRunning
            _note(run_id, State.BACKUP)
        return _reload(run_id, stdout, style)


# ── The work ───────────────────────────────────────────────────────────────


def _reload(run_id, stdout, style):
    problem, details, new_files = Problem.BACKUP, {}, []
    try:
        details["backup"] = backup_database().name
        problem = Problem.LOAD
        _note(run_id, State.LOADING, **details)
        with tempfile.TemporaryDirectory() as folder:
            call_command("build_demo_db", output_dir=folder, stdout=stdout)
            files = [Path(folder) / f"demo_{language}.sqlite3" for language in LANGUAGES]
            # Before the transaction, which locks the rows that it deletes.
            # The service often refuses programs: a missing photo is no error.
            photos = DemoLoader(files[0], stdout, style).fetch_photos(PHOTO_SECONDS)
            with transaction.atomic():
                for file in files:
                    loader = DemoLoader(file, stdout, style, photos)
                    loader.new_files = new_files
                    main = file == files[0]
                    if not loader.load(primary=main, flush=main):
                        raise RuntimeError(f"No home page in {file.name}")
                call_after_the_load(stdout)
                _note(run_id, State.DONE, **details, **_result(loader))
        # They delete or read files, which do not come back with a rollback.
        call_command("clean_photo_uploads", stdout=stdout)
        call_command("remove_card_files", "--apply", stdout=stdout)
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


def call_after_the_load(stdout):
    """What a new site needs. The flush made the site again, with the address of a new one."""
    for command in (
        "configure_sites",
        "restrict_translations",  # only a check: it lists nothing
        "rebuild_references_index",
        "update_index",
    ):
        call_command(command, stdout=stdout, stderr=stdout)


def rows_to_delete():
    """How many rows of each model a reload deletes, as in the dry run of ``load_demo``."""
    with tempfile.TemporaryDirectory() as folder:
        call_command("build_demo_db", lang=LANGUAGES[0], output_dir=folder, stdout=StringIO())
        file = Path(folder) / f"demo_{LANGUAGES[0]}.sqlite3"
        return DemoLoader(file, StringIO(), no_style()).rows_to_delete()


def _result(loader):
    return {
        "pages": Page.objects.filter(depth__gt=1).count(),
        "members": ClubUser.objects.filter(
            username__startswith="demo_", is_superuser=False
        ).count(),
        "photos": len(loader.images),
        "photos_missing": loader.missing_photos,
    }


def backup_database():
    """
    Save a compressed copy of the database and return its path.

    In PRIVATE_MEDIA_ROOT, because the worker can write there, also in Docker, and the
    web server never serves it. Only the last copies made here stay.
    """
    database = connection.settings_dict
    folder = Path(settings.PRIVATE_MEDIA_ROOT) / "backups"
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
