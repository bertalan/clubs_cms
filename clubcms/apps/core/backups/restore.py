"""
Put a copy in place of the site.

``prepare`` only reads. ``apply`` brings everything to this server and checks it before it
changes anything: then the database, in one transaction, then the files, which only have to
be moved. Files that are on the server and not in the copy stay.
"""

import logging
import os
import shutil
from dataclasses import dataclass, field

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command

from apps.core.backups import database, files, recovery_key
from apps.core.backups.deadline import Deadline
from apps.core.backups.destinations.local import disk_errors
from apps.core.backups.engine import SPARE, fetch_database, work_folder
from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import MEDIA, PRIVATE, Manifest, exactly, folder_of

logger = logging.getLogger(__name__)


@dataclass
class Plan:
    manifest: Manifest
    unknown: list  # migrations that this code does not have
    new: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    same: int = 0
    extra: int = 0  # files that are only on this server

    @property
    def to_fetch(self):
        return [*self.new, *self.changed]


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
    return plan


def apply(store, plan, using="default", on_step=lambda step: None):
    if plan.unknown:
        raise BackupError(Problem.NEWER)
    manifest = plan.manifest
    waiting = {root: folder_of(root) / f"{files.RESTORING}{manifest.copy_id}" for root in (MEDIA, PRIVATE)}
    with work_folder(manifest.database_size) as folder:
        try:
            on_step("fetch")
            dump = folder / "database.dump"
            fetch_database(store, manifest, dump)
            fetched = _fetch_files(store, plan, waiting)
            on_step("database")
            database.load(dump, using)
            # From here on the site is the one of the copy: only names change.
            on_step("files")
            for file, path in fetched:
                with disk_errors():
                    _make_folder(file.place.parent, file.root)
                    os.replace(path, file.place)
        finally:
            for path in waiting.values():
                shutil.rmtree(path, ignore_errors=True)


def finish(key=None, destination=None, using="default"):
    """
    Bring the database to this version of the code, and stop the automatic copies: this may
    be only a test, and it has the keys of the real site.

    The keys that somebody has just typed are saved again, because this server may have
    another SECRET_KEY.
    """
    ContentType.objects.clear_cache()
    call_command("migrate", interactive=False, verbosity=0, database=using)
    settings, _created = BackupSettings.objects.using(using).get_or_create(pk=1)
    settings.frequency = BackupSettings.Frequency.OFF
    settings.paused_by_restore = True
    settings.failing_since, settings.failure_told = None, False
    if key:
        settings.recovery_key, settings.new_recovery_key = recovery_key.show(key), ""
    bucket = getattr(destination, "bucket", "")
    if bucket and bucket == settings.s3_bucket:
        settings.s3_key_id, settings.s3_secret = destination.key_id, destination.secret
    settings.save(using=using)
    # The copy was at work when it saved the database.
    BackupRun.objects.using(using).filter(state__in=BackupRun.ACTIVE).delete()


def _fetch_files(store, plan, waiting):
    """[(file, where it waits)], all of them whole."""
    needed = {MEDIA: 0, PRIVATE: 0}
    for file in plan.to_fetch:
        needed[file.root] += file.size
    fetched = []
    for root, path in waiting.items():
        if not needed[root] and not any(file.root == root for file in plan.to_fetch):
            continue
        with disk_errors():
            shutil.rmtree(path, ignore_errors=True)
            path.mkdir(mode=0o700, parents=True)
            if shutil.disk_usage(path).free < sum(needed.values()) + SPARE:
                raise BackupError(Problem.DISK)
    for number, file in enumerate(plan.to_fetch):
        _check_writable(file.place.parent)
        path = waiting[file.root] / str(number)
        name = store.file_name(file.sha256)
        with disk_errors(), open(path, "wb") as target:
            for chunk in exactly(store.get(name), file.size, file.sha256, name):
                target.write(chunk)
        # As Django saves them: the web server has to read the public ones.
        path.chmod(0o644 if file.root == MEDIA else 0o600)
        fetched.append((file, path))
    return fetched


def _check_writable(folder):
    """Now, and not when the database is already the one of the copy."""
    while not folder.exists():
        folder = folder.parent
    if not os.access(folder, os.W_OK):
        logger.error("The site cannot write in %s: does it belong to another user?", folder)
        raise BackupError(Problem.FILES, "a folder that the site cannot change")


def _make_folder(folder, root):
    mode = 0o755 if root == MEDIA else 0o700
    missing = []
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for folder in reversed(missing):
        folder.mkdir(exist_ok=True)
        folder.chmod(mode)
