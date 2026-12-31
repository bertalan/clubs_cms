"""
Make a copy and check it.

Whoever calls these functions is ``alone``: two runs at once would delete each other's
files.
"""

import hashlib
import logging
import os
import platform
import random
import re
import shutil
import tempfile
import time
import tomllib
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

import django
import wagtail
from django.conf import settings
from django.db import connections

from apps.core.backups import cleaning, database, files, installation, places
from apps.core.backups.deadline import Deadline
from apps.core.backups.destinations.local import disk_errors, room
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import MEDIA, Manifest, backups_folder, exactly, new_copy_id
from apps.core.locks import BACKUP_RUN, if_free

logger = logging.getLogger(__name__)

SAMPLE_FILES = 20
SAMPLE_BYTES = 64 * 1024 * 1024
# Seconds. More than any run lasts: the worker stops one after ``jobs.JOB_SECONDS``.
SURELY_OVER = 12 * 60 * 60


@dataclass
class Made:
    manifest: Manifest
    sent: int  # bytes of the files that were not there yet
    sent_names: set = field(default_factory=set)


@contextmanager
def alone():
    """Whether this process may work: False while another one does."""
    with if_free(BACKUP_RUN) as mine:
        if mine:
            _clear_leftovers()
        yield mine


def _clear_leftovers():
    """
    What a killed run left on this server, where nothing is encrypted. Another installation
    can share the folder and be at work now: it has a lock of its own.
    """
    mine, before = installation.name(), time.time() - SURELY_OVER
    with disk_errors():
        for left in backups_folder().glob("work-*"):
            with suppress(FileNotFoundError):  # the other one has just finished
                if left.name.startswith(f"work-{mine}-") or left.stat().st_mtime < before:
                    shutil.rmtree(left, ignore_errors=True)
    for folder in places.folders_of_this_server():
        folder.clean(mine, before)


@contextmanager
def work_folder(needed=0):
    """
    A private folder that goes away at the end, on the disk of the copies: ``/tmp`` is
    often small.
    """
    home, mine = backups_folder(), installation.name()
    with disk_errors():
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if room(home) < needed:
            raise BackupError(Problem.DISK)
        folder = Path(tempfile.mkdtemp(prefix=f"work-{mine}-", dir=home))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ── A new copy ─────────────────────────────────────────────────────────────


def make_copy(
    store, deadline=None, on_step=lambda step: None, damaged=(), using="default",
    allow_no_media=False,
):
    """
    Send a new copy and check it. ``damaged`` files are sent again, even if they are there.

    The database comes first: a photo that arrives in the meantime is one more file in the
    copy, and never a page without its photo. The manifest comes last, when all the rest has
    been checked, so an interrupted copy is not a copy. The files that did arrive stay, and
    the next copy finds them, unless the disk of the server is full.
    """
    deadline = deadline or Deadline()
    copy_id = new_copy_id()
    on_step("database")
    sizes = store.sizes()  # before the long work, because it also tries the connection
    try:
        cleaning.delete_halves(store, sizes)
    except BackupError as error:
        logger.warning("Parts of a copy that was interrupted are still there: %s", error)
    with work_folder(database.size_guess(using)) as folder:
        path = folder / "database.dump"
        migrations = database.applied_migrations(using)
        database.dump(path, using, deadline)
        size, sha256 = _checksum(path, deadline)

        on_step("files")
        found = [files.survey(root, name, deadline) for root, name in files.site_files()]
        found = [file for file in found if file]
        if not allow_no_media:
            _check_media(store, sizes, found)
        there = {
            store.file_name(file.sha256)
            for file in found
            if sizes.get(store.file_name(file.sha256)) == store.stored_size(file.size)
        } - set(damaged)
        new = {file.sha256: file.size for file in found if store.file_name(file.sha256) not in there}
        _check_space(store, size + sum(new.values()))

        manifest = Manifest(
            copy_id=copy_id,
            site=settings.WAGTAILADMIN_BASE_URL,
            versions=versions(using),
            migrations=[list(key) for key in migrations],
            database_size=size,
            database_sha256=sha256,
        )
        made = Made(manifest, sent=size)
        try:
            content = exactly(files.blocks(path), size, sha256, "database.dump")
            store.put(store.database_name(copy_id), deadline.over(content), size)
            for file in found:
                if store.file_name(file.sha256) not in there:
                    file = files.send(store, file, deadline)
                    if file is None:
                        continue
                    made.sent += file.size
                    made.sent_names.add(store.file_name(file.sha256))
                    there.add(store.file_name(file.sha256))
                manifest.files.append(file)

            on_step("check")
            for _chunk in deadline.over(_database_of(store, manifest)):
                pass
            if wrong_sizes(store, manifest) or wrong_content(store, _sample(manifest), deadline):
                raise BackupError(Problem.DAMAGED, "files")
            store.put_manifest(manifest)
            if store.manifest(copy_id) != manifest:
                raise BackupError(Problem.DAMAGED, "manifest.json")
        except BaseException as error:
            full = isinstance(error, BackupError) and error.problem == Problem.DISK
            _discard(store, copy_id, made.sent_names - set(sizes) if full else ())
            raise
    return made


def _checksum(path, deadline):
    digest = hashlib.sha256()
    for block in deadline.over(files.blocks(path)):
        digest.update(block)
    return path.stat().st_size, digest.hexdigest()


def _check_media(store, sizes, found):
    """The disk of the images may be missing: an empty folder is not a good copy of it."""
    copies = store.copies(sizes)
    if not copies or any(file.root == MEDIA for file in found):
        return
    try:
        last = store.manifest(copies[0])
    except BackupError:
        return
    if any(file.root == MEDIA for file in last.files):
        raise BackupError(Problem.EMPTY)


def _check_space(store, needed):
    room_ = store.destination.room()
    if room_ is not None and room_ < needed:
        raise BackupError(Problem.FULL if store.destination.leaves_the_server else Problem.DISK)


def _discard(store, copy_id, files_):
    try:
        for name in (store.manifest_name(copy_id), store.database_name(copy_id), *files_):
            store.delete(name)
    except BackupError as error:
        # The next good copy deletes them: without a manifest it is not a copy.
        logger.warning("Parts of an incomplete copy are still there: %s", error)


# ── Checks ─────────────────────────────────────────────────────────────────


def _database_of(store, manifest):
    return exactly(
        store.get(store.database_name(manifest.copy_id)),
        manifest.database_size,
        manifest.database_sha256,
        "database.dump",
    )


def fetch_database(store, manifest, path, deadline=None):
    """Bring the database to a file that only the site reads, whole and readable."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(descriptor, "wb") as file:
        for chunk in (deadline or Deadline()).over(_database_of(store, manifest)):
            with disk_errors():
                file.write(chunk)
    database.check(path)


def _sample(manifest):
    chosen, total = [], 0
    for file in random.sample(manifest.files, min(SAMPLE_FILES, len(manifest.files))):
        if total + file.size <= SAMPLE_BYTES:
            chosen.append(file)
            total += file.size
    return chosen


def wrong_sizes(store, manifest):
    """The names of the files that are missing or have another size."""
    sizes = store.sizes("files/")
    expected = {store.file_name(f.sha256): store.stored_size(f.size) for f in manifest.files}
    return {name for name, size in expected.items() if sizes.get(name) != size}


def wrong_content(store, chosen, deadline):
    """Read these files whole. Return the names of those that are not as they were."""
    wrong = set()
    for file in {file.sha256: file for file in chosen}.values():
        name = store.file_name(file.sha256)
        try:
            for _chunk in deadline.over(exactly(store.get(name), file.size, file.sha256, name)):
                pass
        except BackupError as error:
            if error.problem not in (Problem.DAMAGED, Problem.MISSING):
                raise
            wrong.add(name)
    return wrong


def check_copy(store, copy_id, deadline=None, part=None, parts=1):
    """
    Read a copy as a restore does. Return the names of the wrong files, and raise if the
    list or the database are not good.

    With ``part`` it reads the content of one file in ``parts``: a different number each
    time covers them all without a full download.
    """
    deadline = deadline or Deadline()
    manifest = store.manifest(copy_id)
    with work_folder(manifest.database_size) as folder:
        fetch_database(store, manifest, folder / "database.dump", deadline)
    wrong = wrong_sizes(store, manifest)
    chosen = [
        file
        for file in manifest.files
        if part is None or int(file.sha256[:8], 16) % parts == part % parts
    ]
    return wrong | wrong_content(store, chosen, deadline)


# ── The code that made the copy ────────────────────────────────────────────


def versions(using="default"):
    return {
        "clubcms": _site_version(),
        "commit": _commit(),
        "django": django.get_version(),
        "wagtail": wagtail.__version__,
        "python": platform.python_version(),
        "postgresql": str(connections[using].pg_version // 10000),
    }


def _site_version():
    try:
        text = (Path(settings.BASE_DIR) / "pyproject.toml").read_text()
        return tomllib.loads(text)["project"]["version"]
    except (OSError, ValueError, KeyError):
        return ""


def _commit():
    """If the site runs from a checkout. The program ``git`` may refuse another owner."""
    git = Path(settings.BASE_DIR).parent / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            branch = head.removeprefix("ref: ")
            if (git / branch).exists():
                head = (git / branch).read_text().strip()
            else:
                packed = (git / "packed-refs").read_text()
                head = next(
                    (line.split()[0] for line in packed.splitlines() if line.endswith(f" {branch}")),
                    "",
                )
    except OSError:
        return ""
    return head[:12] if re.fullmatch(r"[0-9a-f]{40}", head) else ""
