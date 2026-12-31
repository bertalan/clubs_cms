"""
The copies in the background worker.

``nightly`` is in ``core/schedules.py`` and decides if something is due. ``run`` makes a
copy, ``check`` reads an old one again. Both can take hours, so each one is a job with a
limit of its own, and only one works at a time, also with the command line.
"""

import logging
from datetime import timedelta

from django.conf import settings as site_settings
from django.db import transaction
from django.utils import timezone
from django_q.models import OrmQ
from django_q.tasks import async_task

from apps.core.backups import alerts, cleaning, engine, installation, places
from apps.core.backups.deadline import Deadline
from apps.core.backups.models import BackupRun, BackupSettings, Destination
from apps.core.backups.problems import BackupError, Problem
from apps.core.locks import BACKUP_RUN, BACKUP_START, is_locked, one_at_a_time

logger = logging.getLogger(__name__)

State, Frequency = BackupRun.State, BackupSettings.Frequency

JOB_SECONDS = 3 * 60 * 60
# The copy stops by itself a little earlier, so it can clean up and say why. The check after
# it has only the time that is left.
COPY_SECONDS = JOB_SECONDS - 10 * 60
MAX_WAIT = timedelta(hours=1)
CHECK_EVERY = timedelta(days=7)
# Each check of a copy outside the server downloads one file in so many, another part each
# week. On the disk it reads all of them.
CHECK_PARTS = 13
HISTORY = 100  # rows


class AlreadyRunning(Exception):
    """A copy is waiting or running."""


class Paused(Exception):
    """The site comes from a copy, and nobody has said yet that it is the real one."""


# ── Starting ───────────────────────────────────────────────────────────────


def start(user=None):
    """Queue a copy for the worker. Raise ``AlreadyRunning`` or ``Paused`` if it may not start."""
    if installation.is_out_of_reach():
        raise BackupError(Problem.OWNER)
    if installation.is_paused():
        raise Paused
    settings = BackupSettings.load()
    close_interrupted(settings)
    with one_at_a_time(BACKUP_START):
        if is_locked(BACKUP_RUN) or BackupRun.objects.filter(state__in=BackupRun.ACTIVE).exists():
            raise AlreadyRunning
        run_ = BackupRun.objects.create(
            user=user, by_hand=user is not None, **places.place_of(settings)
        )
        run_.job = async_task(
            "apps.core.backups.jobs.run", run_.pk, task_name="backup",
            timeout=JOB_SECONDS, ack_failure=True,
        )
        run_.save(update_fields=["job"])
    return run_


def close_interrupted(settings):
    """A copy whose worker died stays "at work" for ever: here it becomes a failed one."""
    if is_locked(BACKUP_RUN):
        return
    queued = {job.task_id() for job in OrmQ.objects.all()}
    for run_ in BackupRun.objects.filter(state__in=BackupRun.ACTIVE):
        if run_.state == State.WAITING and run_.job in queued:
            continue
        # Again: it may have started or finished between the two questions.
        with transaction.atomic():
            row = BackupRun.objects.select_for_update().get(pk=run_.pk)
            if row.state != run_.state or is_locked(BACKUP_RUN):
                continue
            _finish(row, State.FAILED, problem=Problem.STOPPED)
        alerts.failed(settings, Problem.STOPPED)


def nightly():
    """
    The periodic job: start what is due. Nothing on a demo site: the copies would keep what
    the visitors wrote, which a reload deletes.
    """
    if site_settings.DEMO_SITE:
        return
    settings = BackupSettings.load()
    if installation.is_out_of_reach():
        _nobody_can_start(settings)
        return
    if installation.is_paused():
        return
    close_interrupted(settings)
    if copy_is_due(settings):
        try:
            start()
        except AlreadyRunning:
            pass
    elif check_is_due(settings):
        async_task(
            "apps.core.backups.jobs.check", task_name="backup-check",
            timeout=JOB_SECONDS, ack_failure=True,
        )


def _nobody_can_start(settings):
    """A failed copy like the others, so the page and the email say it."""
    if settings.frequency != Frequency.OFF:
        _finish(BackupRun(**places.place_of(settings)), State.FAILED, problem=Problem.OWNER)
        alerts.failed(settings, Problem.OWNER)


def copy_is_due(settings):
    """
    One good copy for each day, week from Monday, or month. After a failure the next night
    tries again, so the administrators do not read for a month that something is wrong.
    """
    if settings.frequency == Frequency.OFF:
        return False
    if settings.failing_since:
        return True
    last = alerts.last_good_copy(settings)
    if last is None:
        return True

    def period(moment):
        day = timezone.localdate(moment)
        return {
            Frequency.DAILY: day,
            Frequency.WEEKLY: day.isocalendar()[:2],
            Frequency.MONTHLY: (day.year, day.month),
        }[settings.frequency]

    return period(last.created_at) != period(timezone.now())


def check_is_due(settings):
    if settings.last_check and settings.last_check > timezone.now() - CHECK_EVERY:
        return False
    return _copy_to_check(settings) is not None


# ── A copy ─────────────────────────────────────────────────────────────────


def run(run_id):
    """The job of the worker. The queue can deliver it twice: only the first one works."""
    with engine.alone() as mine:
        if not mine or installation.is_paused() or not _claim(run_id):
            return "nothing to do"
        settings = BackupSettings.load()
        run_ = BackupRun.objects.get(pk=run_id)
        deadline = Deadline(COPY_SECONDS)
        _copy(settings, run_, deadline)
        if run_.state == State.DONE and check_is_due(settings):
            _check(settings, deadline)
        return run_.state


def _claim(run_id):
    with one_at_a_time(BACKUP_START):
        run_ = BackupRun.objects.filter(pk=run_id, state=State.WAITING).first()
        if run_ is None:
            return False
        if run_.created_at < timezone.now() - MAX_WAIT:
            _finish(run_, State.FAILED, problem=Problem.LATE)
            alerts.failed(BackupSettings.load(), Problem.LATE)
            return False
        run_.state = State.RUNNING
        run_.save(update_fields=["state"])
        return True


def _copy(settings, run_, deadline):
    def on_step(step):
        run_.step = step
        run_.save(update_fields=["step"])

    try:
        # They may have changed while the job was waiting.
        for name, value in places.place_of(settings).items():
            setattr(run_, name, value)
        store = places.current_store(settings)
        made = engine.make_copy(store, deadline, on_step, damaged=settings.damaged_files)
    except BaseException as error:
        problem = error.problem if isinstance(error, BackupError) else Problem.OTHER
        detail = error.detail if isinstance(error, BackupError) else type(error).__name__
        logger.exception("The copy of the site failed: %s", problem.value)
        _finish(run_, State.FAILED, problem=problem, detail=detail)
        alerts.failed(settings, problem)
        if not isinstance(error, Exception):
            raise  # the worker ends a job that is too slow with SystemExit
        return

    _finish(
        run_, State.DONE, copy_id=made.manifest.copy_id, size=made.manifest.size,
        sent=made.sent, files=len(made.manifest.files), checked_at=timezone.now(),
    )
    if settings.last_check is None:
        # A new copy has just been read: the first check is in a week.
        settings.last_check = timezone.now()
        settings.save(update_fields=["last_check"])
    _files_are_good_again(settings, made.sent_names)
    alerts.worked(settings)
    try:
        _delete_old(settings, store, run_)
    except BackupError as error:
        # The copy is good. The next one tries again.
        logger.warning("The old copies could not be deleted: %s", error)
        run_.problem, run_.detail = error.problem, error.detail
        run_.save(update_fields=["problem", "detail"])


def _finish(run_, state, **values):
    for name, value in {"state": state, "step": "", "finished_at": timezone.now(), **values}.items():
        setattr(run_, name, value)
    run_.detail = run_.detail[:200]
    run_.save()
    old = BackupRun.objects.exclude(state=State.DONE, deleted_at=None).values_list("pk", flat=True)
    BackupRun.objects.filter(pk__in=list(old[HISTORY:])).delete()


def _files_are_good_again(settings, sent):
    """The copies that lacked them are whole again, if none is missing. A check will say."""
    if not settings.damaged_files:
        return
    settings.damaged_files = sorted(set(settings.damaged_files) - sent)
    settings.save(update_fields=["damaged_files"])


# ── Old copies ─────────────────────────────────────────────────────────────


def _delete_old(settings, store, run_):
    here = places.place_of(settings)
    damaged = set(
        BackupRun.objects.filter(**here, state=State.DONE, deleted_at=None)
        .exclude(check_problem="").values_list("copy_id", flat=True)
    )
    cleaning.delete_old(store, run_.copy_id, settings.keep, damaged)
    left = store.copies()
    BackupRun.objects.filter(**here, state=State.DONE, deleted_at=None).exclude(
        copy_id__in=left
    ).update(deleted_at=timezone.now())
    if alerts.good_copies(settings).count() >= settings.keep:
        _delete_former(settings, store, here)


def _delete_former(settings, store, here):
    """
    There are enough copies outside the server with the key in use. The ones on the server
    and the ones of an earlier key in the same place have the data of people who may have
    left, so they go. Copies in another place, or of another installation, are for a person
    to delete.
    """
    if not store.destination.leaves_the_server:
        return
    mine = here["installation"]
    copies = BackupRun.objects.filter(state=State.DONE, deleted_at=None, installation=mine)
    former_keys = copies.filter(destination=here["destination"], place=here["place"]).exclude(
        key_name__in=["", here["key_name"]]
    )
    for name in set(former_keys.values_list("key_name", flat=True)):
        cleaning.delete_all(store.destination, mine, name)
        copies.filter(place=here["place"], key_name=name).update(deleted_at=timezone.now())
    local = copies.filter(destination=Destination.LOCAL)
    if local.exists():
        store = places.local_store()
        cleaning.check_apart(store, places.safety_store().destination)
        cleaning.delete_all(store.destination, mine)
        local.update(deleted_at=timezone.now())


# ── The check of the copies that are already there ─────────────────────────


def check():
    """The job of the worker for the nights without a copy."""
    with engine.alone() as mine:
        settings = BackupSettings.load()
        if not mine or installation.is_paused() or not check_is_due(settings):
            return "nothing to do"
        return _check(settings, Deadline(COPY_SECONDS))


def _copy_to_check(settings):
    """The one that nobody has read for the longest time."""
    return (
        BackupRun.objects.filter(
            **places.place_of(settings), state=State.DONE, deleted_at=None
        ).order_by("checked_at", "pk").first()
    )


def _check(settings, deadline):
    run_ = _copy_to_check(settings)
    problem, damaged = "", set()
    try:
        store = places.current_store(settings)
        # The copies on the disk, and one that had a problem, are read whole.
        whole = run_.check_problem or not store.destination.leaves_the_server
        part = None if whole else timezone.localdate().toordinal() // 7
        damaged = engine.check_copy(
            store, run_.copy_id, deadline, part=part, parts=CHECK_PARTS
        )
        if damaged:
            problem = Problem.DAMAGED
    except BackupError as error:
        if error.problem not in (Problem.DAMAGED, Problem.MISSING):
            # Nothing is known about the copy: the service did not answer, for example.
            # The next night tries again.
            logger.warning("The check of a copy did not finish: %s", error)
            return "no answer"
        problem = error.problem
    now = timezone.now()
    run_.checked_at, run_.check_problem = now, problem
    run_.save(update_fields=["checked_at", "check_problem"])
    settings.last_check = now
    settings.damaged_files = sorted(set(settings.damaged_files) | damaged)
    settings.save(update_fields=["last_check", "damaged_files"])
    if problem:
        logger.error("The copy %s has a problem: %s", run_.copy_id, problem.value)
        alerts.failed(settings, problem)
    return problem or "good"
