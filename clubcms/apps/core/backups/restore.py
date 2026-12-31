"""
Put a copy in place of the site.

``prepare`` only reads. ``apply`` brings everything to this server and checks it before it
changes anything. Then the database, in one transaction, and then the files: each one waits
in its own folder, also when that is on another disk, so it only has to change its name.
Files that are on the server and not in the copy stay.
"""

import logging
import os
from collections import Counter
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command

from apps.core.backups import database, files, installation, recovery_key
from apps.core.backups.deadline import Deadline
from apps.core.backups.destinations.local import disk_errors, room
from apps.core.backups.engine import fetch_database, work_folder, wrong_sizes
from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import MEDIA, Manifest, exactly

logger = logging.getLogger(__name__)


class DamagedFiles(BackupError):
    """The copy does not have these files any more, or not as they were."""

    def __init__(self, files_):
        super().__init__(Problem.DAMAGED, f"{len(files_)} files")
        self.files = files_


@dataclass
class Plan:
    manifest: Manifest
    unknown: list  # migrations that this code does not have
    new: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    same: int = 0
    extra: int = 0  # files that are only on this server
    damaged: list = field(default_factory=list)  # among ``new`` and ``changed``
    skip_damaged: bool = False  # restore all the rest

    @property
    def to_fetch(self):
        damaged = set(self.damaged)
        return [file for file in (*self.new, *self.changed) if file not in damaged]


def prepare(store, copy_id):
    """What a restore would do. It reads the list of the copy and the files of the site."""
    manifest = store.manifest(copy_id)
    plan = Plan(manifest, database.unknown_migrations(manifest.migrations))
    for file in manifest.files:
        if not file.place.exists():
            plan.new.append(file)
        elif files.survey(file.root, file.path, Deadline()) == file:
            plan.same += 1
        else:
            plan.changed.append(file)
    listed = {(file.root, file.path) for file in manifest.files}
    plan.extra = sum(1 for item in files.site_files() if item not in listed)
    wrong = wrong_sizes(store, manifest)
    plan.damaged = [file for file in plan.to_fetch if store.file_name(file.sha256) in wrong]
    return plan


def apply(store, plan, using="default", on_step=lambda step: None, before=lambda: None):
    """
    ``before`` runs when everything is on this server, because the download can take hours.
    It makes the copy of the site as it is, and its name is what both return.

    The copies are paused just before the database changes. So a site that is half restored,
    for whatever reason, makes none.
    """
    if plan.unknown:
        raise BackupError(Problem.NEWER)
    if plan.damaged and not plan.skip_damaged:
        raise DamagedFiles(plan.damaged)
    files.remove_waiting()
    with work_folder(plan.manifest.database_size) as folder, _fetched_files() as (fetched, folders):
        on_step("fetch")
        dump = folder / "database.dump"
        fetch_database(store, plan.manifest, dump)
        database.check_locks(dump, using)
        _fetch_files(store, plan, fetched, folders)
        result = before()
        on_step("database")

        def last_thing():
            installation.pause(result or "")
            on_step("commit")

        database.load(dump, using, last_thing)
        on_step("files")
        for file, path in fetched:
            with disk_errors():
                os.replace(path, file.place)
    return result


def finish(key=None, destination=None, using="default"):
    """
    Bring the database to this version of the code.

    The keys that somebody has just typed are saved again, because this server may have
    another SECRET_KEY.
    """
    ContentType.objects.clear_cache()
    call_command("migrate", interactive=False, verbosity=0, database=using)
    settings, _created = BackupSettings.objects.using(using).get_or_create(pk=1)
    settings.failing_since, settings.failure_told = None, False
    if key:
        settings.recovery_key, settings.new_recovery_key = recovery_key.show(key), ""
    bucket = getattr(destination, "bucket", "")
    if bucket and bucket == settings.s3_bucket:
        settings.s3_key_id, settings.s3_secret = destination.key_id, destination.secret
    settings.save(using=using)
    # The copy was at work when it saved the database.
    BackupRun.objects.using(using).filter(state__in=BackupRun.ACTIVE).delete()


# ── The files ──────────────────────────────────────────────────────────────


@contextmanager
def _fetched_files():
    """[(file, where it waits)] and [new folder]. At the end what is not in use goes away."""
    fetched, folders = [], []
    try:
        yield fetched, folders
    finally:
        for _file, path in fetched:
            path.unlink(missing_ok=True)
        for folder in reversed(folders):
            with suppress(OSError):  # it has files
                folder.rmdir()


def _fetch_files(store, plan, fetched, folders):
    """Bring them where ``apply`` only has to change their names, all of them whole."""
    to_fetch = plan.to_fetch
    _check_places(to_fetch)
    for number, file in enumerate(to_fetch):
        folder, name = file.place.parent, store.file_name(file.sha256)
        path = folder / files.waiting_name(plan.manifest.copy_id, number)
        with disk_errors():
            _make_folder(folder, file.root, folders)
        fetched.append((file, path))
        try:
            with disk_errors(), open(path, "wb", opener=_private) as target:
                for chunk in exactly(store.get(name), file.size, file.sha256, name):
                    target.write(chunk)
        except BackupError as error:
            if error.problem not in (Problem.DAMAGED, Problem.MISSING):
                raise
            if not plan.skip_damaged:
                raise DamagedFiles([file]) from error
            plan.damaged.append(file)
            fetched.pop()
            path.unlink(missing_ok=True)
            continue
        with disk_errors():
            # As Django saves them: the web server has to read the public ones.
            path.chmod(0o644 if file.root == MEDIA else 0o600)


def _check_places(to_fetch):
    """Now, and not when the database is already the one of the copy."""
    needed, on_disk = Counter(), {}
    for file in to_fetch:
        needed[_nearest(file.place.parent)] += file.size
    for folder, size in needed.items():
        if not os.access(folder, os.W_OK):
            logger.error("The site cannot write in %s: does it belong to another user?", folder)
            raise BackupError(Problem.FILES, "a folder that the site cannot change")
        first, total = on_disk.get(folder.stat().st_dev, (folder, 0))
        on_disk[folder.stat().st_dev] = first, total + size
    if any(room(folder) < size for folder, size in on_disk.values()):
        raise BackupError(Problem.DISK)


def _nearest(folder):
    """The folder, or the first one above it that is there."""
    while not folder.exists():
        folder = folder.parent
    return folder


def _private(path, flags):
    return os.open(path, flags, 0o600)


def _make_folder(folder, root, made):
    """Add to ``made`` the folders that were not there."""
    if folder.exists():
        return
    _make_folder(folder.parent, root, made)
    folder.mkdir()
    made.append(folder)
    folder.chmod(0o755 if root == MEDIA else 0o700)
