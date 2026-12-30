"""
Which installation this is, and whether it may make copies.

A test server made from a copy has the recovery key and the bucket of the real site. So each
installation writes, and deletes, only in a folder with a name of its own, and after a
restore it makes no copy until a superuser says that it is the real site.

Neither answer is in the database, because a restore replaces it. They are files next to the
copies, in the folder that no copy has inside.
"""

import hashlib
import os
import re
import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.db import ProgrammingError, connection, transaction

from apps.core.backups.destinations.local import disk_errors
from apps.core.backups.store import COPY_ID, backups_folder
from apps.core.locks import BACKUP_START, one_at_a_time


def name():
    """
    The name of the folder of this installation.

    A test made with all the files of the site has the same number, so the database and the
    address of the site count too. When one of them changes, the only cost is space: the old
    copies stay until somebody deletes them.
    """
    address = urlsplit(settings.WAGTAILADMIN_BASE_URL).netloc.lower()
    parts = "\n".join([_number(), *_database(), address])
    return f"site-{hashlib.sha256(parts.encode()).hexdigest()[:12]}"


def _number():
    path = backups_folder() / "installation"
    if not (number := _read(path)):
        with one_at_a_time(BACKUP_START):
            if not (number := _read(path)):
                number = secrets.token_hex(16)
                _write(path, number)
    return number


def _read(path):
    with disk_errors():
        text = path.read_text() if path.exists() else ""
    return text if re.fullmatch(r"[0-9a-f]{32}", text) else ""


def _database():
    """Where it is, and its name there: a test can be in another one of the same server."""
    values = connection.settings_dict
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        name_ = cursor.fetchone()[0]
    return [_database_server(), str(values["HOST"]), str(values["PORT"]), name_]


def _database_server():
    """The number that PostgreSQL gives to a server when it is installed."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT system_identifier FROM pg_control_system()")
            return str(cursor.fetchone()[0])
    except ProgrammingError:  # not every service lets its users see it
        return ""


# ── The pause after a restore ──────────────────────────────────────────────


def pause(safety=""):
    """
    ``safety`` is the copy of the site as it was before this restore. The first one since the
    pause began stays in the file: the others can be of a restore that stopped in the middle.
    """
    if not way_back():
        text = "This site comes from a copy: see docs/backups.md.\n"
        _write(_pause_file(), text + (f"Before that it was as in the copy {safety}.\n" if safety else ""))


def way_back():
    """The copy of the site before the first restore, or nothing. No rotation deletes it."""
    with disk_errors():
        path = _pause_file()
        found = re.search(COPY_ID, path.read_text()) if path.exists() else None
    return found[0] if found else ""


def is_paused():
    """Also when the site cannot know: no copy is better than the one of a test."""
    return _is_there(_pause_file()) is not False


def is_out_of_reach():
    """Whether the folder is closed to the site, for example because root made it."""
    return _is_there(_pause_file()) is None


def _is_there(path):
    """Or None if nobody can say."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return None
    return True


def end_pause():
    with disk_errors():
        _pause_file().unlink(missing_ok=True)


def _pause_file():
    return backups_folder() / "paused"


def _write(path, text):
    """The whole file or nothing, also if the server stops."""
    new = path.with_name(f"{path.name}.new")
    with disk_errors():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with open(descriptor, "w") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        new.replace(path)
