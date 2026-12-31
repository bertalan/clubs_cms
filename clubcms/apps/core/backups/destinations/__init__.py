"""
Where the copies go.

A destination keeps files with a name and knows nothing about what is in them. To add one,
write the five methods below, a choice in ``BackupSettings.Destination`` and a case in
``from_settings``.

A service that signs in with OAuth fits too. It gets the row of the settings, so it can save
a new refresh token, and ``send`` knows the size in advance, as the resumable uploads of
those services want.
"""

import re
import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass

from apps.core.backups.problems import BackupError, Problem

# What this engine writes: small ASCII names, good for every service and file system.
NAME = re.compile(r"[a-z0-9][a-z0-9-]*(/[A-Za-z0-9][A-Za-z0-9.-]*)*")


@dataclass(frozen=True)
class Stored:
    name: str
    size: int


class Destination(ABC):
    """
    Every method raises ``BackupError`` when it does not work, with a ``Problem`` that a
    person understands.
    """

    # If so, the copies are encrypted before they go there.
    leaves_the_server = True

    @abstractmethod
    def send(self, name, chunks, size):
        """
        Save a file of ``size`` bytes, in place of one with the same name.

        The whole file or nothing: if ``chunks`` raises or the network fails, no file with
        this name appears, and an earlier one stays as it was.
        """

    @abstractmethod
    def list(self, prefix=""):
        """An iterator of ``Stored``: the files whose name begins with ``prefix``."""

    @abstractmethod
    def fetch(self, name):
        """The content, as an iterator of bytes. ``Problem.MISSING`` if there is no file."""

    @abstractmethod
    def delete(self, name):
        """No error if the file is not there."""

    def check_readable(self, prefix):
        """
        An error if ``list`` would pass over a part of this. Before a deletion, because what
        is not in the list can still need the files that are.
        """

    def room(self):
        """The bytes that a copy may still send, or None if the service does not say."""
        return None

    def test(self):
        """Do once, with a small file, all that a copy needs."""
        name, content = f"test/{secrets.token_hex(8)}", secrets.token_bytes(100)
        self.send(name, [content], len(content))
        try:
            if [item.size for item in self.list(name)] != [len(content)]:
                raise BackupError(Problem.ANSWER, "list")
            if b"".join(self.fetch(name)) != content:
                raise BackupError(Problem.ANSWER, "read")
        finally:
            self.delete(name)
        if list(self.list(name)):
            raise BackupError(Problem.ANSWER, "delete")
