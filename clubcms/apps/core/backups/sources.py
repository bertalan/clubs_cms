"""
The copies as the command line finds them, also on a new server where nothing is saved.

A place can hold the copies of more than one recovery key and of more than one
installation: see ``store.py``. The copies of the server have no key.
"""

import re
from dataclasses import dataclass

from apps.core.backups import installation, places, recovery_key
from apps.core.backups.destinations.local import LocalFolder
from apps.core.backups.destinations.s3 import S3
from apps.core.backups.models import BackupSettings, Destination
from apps.core.backups.problems import BackupError
from apps.core.backups.store import COPY_ID, INSTALLATION, Store, moment_of
from apps.core.secret_field import is_unreadable

LIST = re.compile(
    rf"(?:([0-9a-f]{{12}})/)?({INSTALLATION})/copies/({COPY_ID})/manifest\.json"
)
# Settings of a new server: the command asks for them, and the secrets are never arguments.
S3_OPTIONS = ("endpoint", "region", "bucket", "folder", "key_id")


class NoSuchCopy(Exception):
    """The place has no copy with this name."""


class ManyInstallations(Exception):
    """The latest copy of which one? The latest of all can be the one of a test."""


class WrongKey(Exception):
    """A good recovery key, but not the one of this copy."""


@dataclass(frozen=True, order=True)
class Found:
    copy_id: str
    key_name: str  # empty for a copy that is not encrypted
    installation: str

    @property
    def moment(self):
        return moment_of(self.copy_id)


class Source:
    """A destination, with the copies that are in it. ``ask`` gives a secret by its name."""

    def __init__(self, destination, ask, saved_key=None):
        self.destination = destination
        self.ask = ask
        self.saved_key = saved_key
        self.used_key = None

    def copies(self):
        found = (LIST.fullmatch(item.name) for item in self.destination.list())
        return sorted((Found(m[3], m[1] or "", m[2]) for m in found if m), reverse=True)

    def find(self, copy_id):
        copies = [copy for copy in self.copies() if copy_id in ("latest", copy.copy_id)]
        if not copies:
            raise NoSuchCopy
        if copy_id == "latest":
            mine = [copy for copy in copies if copy.installation == installation.name()]
            if not mine and len({copy.installation for copy in copies}) > 1:
                raise ManyInstallations
            copies = mine or copies
        return copies[0]

    def store(self, copy):
        """The store that opens the copy. It asks for the key only if the site has not got it."""
        if not copy.key_name:
            # Unencrypted, in a folder of this server.
            return Store(self.destination, copy.installation)
        key = self.saved_key
        if not key or recovery_key.name_of(key) != copy.key_name:
            key = recovery_key.read(self.ask("recovery key"))
        if recovery_key.name_of(key) != copy.key_name:
            raise WrongKey(copy.key_name)
        self.used_key = key
        return Store(self.destination, copy.installation, key)


def from_settings(ask):
    settings = _settings()
    if settings.destination == Destination.LOCAL:
        return on_this_server()
    if not settings.s3_secret or is_unreadable(settings.s3_secret):
        settings.s3_secret = ask("secret key")
    return Source(places.s3(settings), ask, _saved_key(settings))


def on_this_server():
    return Source(places.local_store().destination, ask=None)


def before_restore():
    return Source(places.safety_store().destination, ask=None)


def in_a_folder(path, ask):
    return Source(LocalFolder(path), ask, _saved_key(_settings()))


def in_the_cloud(options, ask):
    return Source(S3(**options, secret=ask("secret key")), ask, _saved_key(_settings()))


def _settings():
    """The saved ones, or empty ones on a new server, where the table is not there."""
    from django.db import connection

    if BackupSettings._meta.db_table in connection.introspection.table_names():
        return BackupSettings.load()
    return BackupSettings()


def _saved_key(settings):
    try:
        return places.saved_key(settings)
    except (BackupError, recovery_key.NotAKey):
        return None
