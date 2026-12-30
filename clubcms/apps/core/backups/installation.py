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
from apps.core.backups.store import backups_folder
from apps.core.locks import BACKUP_START, one_at_a_time


def name():
    """
    The name of the folder of this installation.

    A server cloned with all its files has the same number, so the server of the database
    and the address of the site count too. When one of them changes, the only cost is space:
    the old copies stay until somebody deletes them.
    """
    parts = [_number(), _database_server(), urlsplit(settings.WAGTAILADMIN_BASE_URL).netloc.lower()]
    return f"site-{hashlib.sha256('/'.join(parts).encode()).hexdigest()[:12]}"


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


def _database_server():
    """The number that PostgreSQL gives to a server when it is installed."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT system_identifier FROM pg_control_system()")
            return str(cursor.fetchone()[0])
    except ProgrammingError:  # not every service lets its users see it
        return ""


# ── The pause after a restore ──────────────────────────────────────────────


def pause():
    _write(_pause_file(), "This site comes from a copy: see docs/backups.md.\n")


def is_paused():
    return _pause_file().exists()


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
