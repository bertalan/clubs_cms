"""A folder on this server."""

import errno
import os
import secrets
import shutil
from contextlib import contextmanager, suppress
from pathlib import Path

from apps.core.backups.destinations import NAME, Destination, Stored
from apps.core.backups.problems import BackupError, Problem

PARTIAL = ".partial"
BLOCK = 1024 * 1024
# What stays free on the disk, where the database often is too: a tenth of it, but not more
# bytes than these. The first number is for the copies that stay here and grow every night,
# the second one for temporary files and restores, which must work also on a disk that is
# almost full.
RESERVE = 10 * 1024**3
SMALL_RESERVE = 500 * 1024**2


@contextmanager
def disk_errors():
    try:
        yield
    except OSError as error:
        problem = {
            errno.ENOSPC: Problem.DISK, errno.EDQUOT: Problem.DISK,
            errno.EACCES: Problem.OWNER, errno.EPERM: Problem.OWNER,
        }.get(error.errno, Problem.OTHER)
        # Without the path: it is not for the page of the admin.
        raise BackupError(problem, errno.errorcode.get(error.errno, "OSError")) from error


def room(folder, reserve=SMALL_RESERVE):
    """The bytes that a copy or a restore may write on this disk."""
    disk = shutil.disk_usage(folder)
    return disk.free - min(disk.total // 10, reserve)


class LocalFolder(Destination):
    """Only the user of the site reads it: it holds personal data and is not encrypted."""

    leaves_the_server = False

    def __init__(self, folder, reserve=RESERVE):
        self.folder = Path(folder)
        self.reserve = reserve

    def _path(self, name):
        if not NAME.fullmatch(name):
            raise ValueError(f"Not a name of this engine: {name!r}")
        return self.folder / name

    def send(self, name, chunks, size):
        path = self._path(name)
        partial = path.with_name(f"{path.name}.{secrets.token_hex(4)}{PARTIAL}")
        try:
            with disk_errors():
                # Not with ``mode``, which counts only for the last folder.
                for folder in reversed([path.parent, *path.parent.parents]):
                    if folder.is_relative_to(self.folder) or not folder.exists():
                        folder.mkdir(mode=0o700, exist_ok=True)
                descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open(descriptor, "wb") as file:
                for chunk in chunks:
                    with disk_errors():
                        file.write(chunk)
                with disk_errors():
                    file.flush()
                    os.fsync(file.fileno())
                    if file.tell() != size:
                        raise ValueError(f"{file.tell()} bytes in place of {size}")
            with disk_errors():
                partial.rename(path)
        finally:
            partial.unlink(missing_ok=True)

    def list(self, prefix=""):
        # The prefix can end in the middle of a name: the folder above has them all.
        start = self.folder / prefix.rpartition("/")[0]
        for folder, folders, files in os.walk(start):
            folders.sort()
            for file in sorted(files):
                path = Path(folder, file)
                name = path.relative_to(self.folder).as_posix()
                if name.startswith(prefix) and not file.endswith(PARTIAL):
                    with disk_errors():
                        size = path.stat().st_size
                    yield Stored(name, size)

    def check_readable(self, prefix):
        def fail(error):
            if not isinstance(error, FileNotFoundError):
                raise error

        with disk_errors():
            for folder, folders, _files in os.walk(self.folder / prefix, onerror=fail):
                if any(os.path.islink(os.path.join(folder, name)) for name in folders):
                    raise BackupError(Problem.OTHER, "a linked folder")

    def fetch(self, name):
        path = self._path(name)
        with disk_errors():
            there = path.is_file()
        if not there:
            raise BackupError(Problem.MISSING, name)
        with disk_errors(), open(path, "rb") as file:
            while block := file.read(BLOCK):
                yield block

    def delete(self, name):
        path = self._path(name)
        with disk_errors():
            path.unlink(missing_ok=True)
            for folder in path.parents:
                if folder == self.folder or folder.is_symlink() or not folder.is_dir():
                    break
                if any(folder.iterdir()):
                    break
                folder.rmdir()

    def clean(self, mine, before):
        """
        Remove what runs that were killed left behind. Only while nobody else writes in the
        folder ``mine``. In the others somebody may, so there only what has not changed since
        ``before``.
        """
        with disk_errors():
            for path in self.folder.rglob(f"*{PARTIAL}"):
                with suppress(OSError):
                    if path.is_relative_to(self.folder / mine) or path.stat().st_mtime < before:
                        path.unlink()

    def room(self):
        return room(self._disk(), self.reserve)

    def free_space(self):
        return shutil.disk_usage(self._disk()).free

    def _disk(self):
        folder = self.folder
        while not os.path.exists(folder):  # also False for a folder that is closed to the site
            folder = folder.parent
        return folder
