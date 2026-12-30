"""The images, the documents and the private files of the site, as a copy sees them."""

import hashlib
import logging
import os
import re
from pathlib import Path

from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import (
    COPY_ID, MEDIA, PRIVATE, File, backups_folder, exactly, folder_of,
)

logger = logging.getLogger(__name__)

BLOCK = 1024 * 1024
ATTEMPTS = 3  # for a file that changes while it is read
WAITING = re.compile(rf"\.restore-{COPY_ID}-\d+")


def waiting_name(copy_id, number):
    """The name of a file in the folder where it goes, until a restore has all of them."""
    return f".restore-{copy_id}-{number}"


def site_files():
    """(root, path in the root) of every file. A link to a folder counts as a folder."""
    for root, path in _walk():
        if not WAITING.fullmatch(path.name) and path.is_file():
            yield root, path.relative_to(folder_of(root)).as_posix()


def remove_waiting():
    """What a restore that was killed left. Only while no other one is at work."""
    for _root, path in _walk():
        if WAITING.fullmatch(path.name):
            path.unlink(missing_ok=True)


def _walk():
    for root in (MEDIA, PRIVATE):
        base, seen = folder_of(root), set()
        if not base.is_dir():
            continue
        for folder, folders, files in os.walk(base, followlinks=True, onerror=_unreadable):
            real = os.path.realpath(folder)
            if real in seen:  # a link to a folder above
                folders.clear()
                continue
            seen.add(real)
            if root == PRIVATE and Path(folder) == base:
                folders[:] = [name for name in folders if name != backups_folder().name]
            folders.sort()
            for name in sorted(files):
                yield root, Path(folder, name)


def _unreadable(error):
    # The path is only in the log: the name of a file can say who sent it.
    logger.error("A file of the site cannot be read: %s", error)
    raise BackupError(Problem.FILES, type(error).__name__) from error


def blocks(path):
    with open(path, "rb") as file:
        while block := file.read(BLOCK):
            yield block


def survey(root, path, deadline):
    """The ``File`` with its checksum, or None if somebody has just deleted it."""
    digest, size = hashlib.sha256(), 0
    try:
        for block in deadline.over(blocks(folder_of(root) / path)):
            digest.update(block)
            size += len(block)
    except FileNotFoundError:
        return None
    except OSError as error:
        _unreadable(error)
    return File(root, path, size, digest.hexdigest())


def send(store, file, deadline):
    """
    Send a file of the site. Return it as it was sent: it may have changed after the
    survey. None if it is not there any more.
    """
    for _attempt in range(ATTEMPTS):
        content = exactly(blocks(file.place), file.size, file.sha256, "file of the site")
        try:
            store.put(store.file_name(file.sha256), deadline.over(content), file.size)
            return file
        except FileNotFoundError:
            return None
        except PermissionError as error:
            _unreadable(error)
        except BackupError as error:
            if error.problem != Problem.DAMAGED:
                raise
        file = survey(file.root, file.path, deadline)
        if file is None:
            return None
    raise BackupError(Problem.FILES, "a file that always changes")
