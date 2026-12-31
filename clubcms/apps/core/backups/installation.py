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
from apps.core.backups.store import COPY_ID, INSTALLATION, backups_folder
from apps.core.locks import BACKUP_START, one_at_a_time

# One server by three names. An empty host is not here: PostgreSQL chooses what it means.
THIS_SERVER = ("localhost", "127.0.0.1", "::1")


def name():
    """
    The name of the folder of this installation.

    A test made with all the files of the site has the same number, so the database and the
    address of the site count too. When one of them changes, the only cost is space: the old
    copies stay until somebody deletes them.

    A database on this server has the name that it got first, also if the settings write
    ``localhost`` in another way from then on.
    """
    host, name_with = str(connection.settings_dict["HOST"]), _namer()
    if host not in THIS_SERVER:
        return name_with(host)
    names = [name_with(other) for other in (host, *THIS_SERVER)]
    return _once(f"{name_with(THIS_SERVER[0])}.name", INSTALLATION, lambda: _in_use(names))


def _namer():
    """A function from the host of the database to the name of the installation."""
    number, server, database = _number(), _database_server(), _database_name()
    port = str(connection.settings_dict["PORT"])
    address = urlsplit(settings.WAGTAILADMIN_BASE_URL).netloc.lower()

    def name_with(host):
        parts = "\n".join([number, server, host, port, database, address])
        return f"site-{hashlib.sha256(parts.encode()).hexdigest()[:12]}"

    return name_with


def _in_use(names):
    """The first one with copies here: they are of a version that told the three hosts apart."""
    with disk_errors():
        with_copies = [name for name in names if any(backups_folder().glob(f"*/{name}"))]
    return (with_copies or names)[0]


def _number():
    return _once("installation", r"[0-9a-f]{32}", lambda: secrets.token_hex(16))


def _once(file, pattern, make):
    """What ``make`` said the first time, from a file next to the copies."""
    path = backups_folder() / file
    if not (text := _read(path, pattern)):
        with one_at_a_time(BACKUP_START):
            if not (text := _read(path, pattern)):
                text = make()
                _write(path, text)
    return text


def _read(path, pattern):
    with disk_errors():
        text = path.read_text() if path.exists() else ""
    return text if re.fullmatch(pattern, text) else ""


def _database_name():
    """A test can be in another database of the same server."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        return cursor.fetchone()[0]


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
