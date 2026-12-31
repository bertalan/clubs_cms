"""
Where each part of a copy is.

    copies/20261230T010000Z-1a2b3c/database.dump
    copies/20261230T010000Z-1a2b3c/manifest.json   written last: without it there is no copy
    files/9f/9f86d081…                             one for each different content

The files of the site are kept once, under a name made from their content, and every copy
has the list of all its files. So a copy sends only what is new, and each one can be
restored without the others.

All of it is in a folder of the installation that makes the copies: two sites with the same
keys never touch each other's files. Outside the server everything is encrypted, and that
folder is in another one, with the public name of the recovery key.
"""

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from secrets import token_hex

from django.conf import settings

from apps.core.backups import recovery_key, sealed
from apps.core.backups.problems import BackupError, Problem

FORMAT = 1
COPY_ID = r"\d{8}T\d{6}Z-[0-9a-f]{6}"
INSTALLATION = r"site-[0-9a-f]{12}"
# Only these are ever deleted.
OURS = re.compile(
    rf"copies/{COPY_ID}/(manifest\.json|database\.dump)|files/[0-9a-f]{{2}}/[0-9a-f]{{64}}"
)
MEDIA, PRIVATE = "media", "private"


def folder_of(root):
    return Path({MEDIA: settings.MEDIA_ROOT, PRIVATE: settings.PRIVATE_MEDIA_ROOT}[root])


def backups_folder():
    """In the private folder, which the web server never reads. Not part of the copies."""
    return folder_of(PRIVATE) / "backups"


def folder_name(installation, key_name=""):
    """Where an installation keeps the copies of one recovery key, or those without a key."""
    if not re.fullmatch(INSTALLATION, installation):
        raise ValueError(f"Not an installation: {installation!r}")
    return f"{key_name}/{installation}/" if key_name else f"{installation}/"


def new_copy_id():
    """The order of the names is the order in time: the microseconds come before chance."""
    now = datetime.now(UTC)
    return f"{now:%Y%m%dT%H%M%SZ}-{now.microsecond:05x}{token_hex(1)[0]}"


def moment_of(copy_id):
    return datetime.strptime(copy_id[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


@dataclass(frozen=True)
class File:
    root: str  # MEDIA or PRIVATE
    path: str
    size: int
    sha256: str

    @property
    def place(self):
        return folder_of(self.root) / self.path


@dataclass
class Manifest:
    copy_id: str
    site: str
    versions: dict
    migrations: list
    database_size: int
    database_sha256: str
    files: list = field(default_factory=list)

    @property
    def size(self):
        return self.database_size + sum(file.size for file in self.files)

    def to_bytes(self):
        return json.dumps({"format": FORMAT, **asdict(self)}, indent=1).encode()

    @classmethod
    def from_bytes(cls, content):
        """A file outside the folders of the site stops everything: nobody writes it."""
        try:
            values = json.loads(content)
            version = values.pop("format")
            if version > FORMAT:
                raise BackupError(Problem.NEWER, f"manifest {version}")
            values["files"] = [File(**item) for item in values["files"]]
            for file in values["files"]:
                path = PurePosixPath(file.path)
                if (
                    file.root not in (MEDIA, PRIVATE)
                    or path.is_absolute()
                    or not path.parts
                    or ".." in path.parts
                    or "\0" in file.path
                ):
                    raise ValueError("path")
            return cls(**values)
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise BackupError(Problem.DAMAGED, "manifest.json") from error


class Store:
    """
    The copies of one installation in one destination, made with one recovery key.

    ``key`` is None only for copies that stay on the server.
    """

    def __init__(self, destination, installation, key=None):
        if destination.leaves_the_server and not key:
            raise BackupError(Problem.KEYS, "recovery key")
        self.destination = destination
        self.key = key
        self.folder = folder_name(installation, recovery_key.name_of(key) if key else "")
        self.name_key = recovery_key.derive(key, b"file names") if key else None

    # ── Names ──────────────────────────────────────────────────────────────

    def file_name(self, sha256):
        """Outside, not the checksum itself: it would tell who has the same photo."""
        if self.name_key:
            sha256 = hmac.new(self.name_key, bytes.fromhex(sha256), hashlib.sha256).hexdigest()
        return f"files/{sha256[:2]}/{sha256}"

    @staticmethod
    def database_name(copy_id):
        return f"copies/{copy_id}/database.dump"

    @staticmethod
    def manifest_name(copy_id):
        return f"copies/{copy_id}/manifest.json"

    # ── Files ──────────────────────────────────────────────────────────────

    def put(self, name, chunks, size):
        if self.key:
            chunks = sealed.seal(chunks, self.key, name)
        self.destination.send(self.folder + name, chunks, self.stored_size(size))

    def get(self, name):
        """The content. Good only once the iterator ends without an error."""
        chunks = self.destination.fetch(self.folder + name)
        return sealed.unseal(chunks, self.key, name) if self.key else chunks

    def stored_size(self, size):
        return sealed.sealed_size(size) if self.key else size

    def sizes(self, prefix=""):
        """{name: bytes at the destination} of the files of this engine."""
        found = {}
        for item in self.destination.list(self.folder + prefix):
            name = item.name.removeprefix(self.folder)
            if OURS.fullmatch(name):
                found[name] = item.size
        return found

    def delete(self, name):
        if not OURS.fullmatch(name):
            raise ValueError(f"Not a file of a copy: {name!r}")
        self.destination.delete(self.folder + name)

    # ── Copies ─────────────────────────────────────────────────────────────

    def copies(self, sizes=None):
        """The complete copies, the newest first."""
        names = self.sizes("copies/") if sizes is None else sizes
        return sorted(
            (name.split("/")[1] for name in names if name.endswith("/manifest.json")),
            reverse=True,
        )

    def put_manifest(self, manifest):
        content = manifest.to_bytes()
        self.put(self.manifest_name(manifest.copy_id), [content], len(content))

    def manifest(self, copy_id):
        manifest = Manifest.from_bytes(b"".join(self.get(self.manifest_name(copy_id))))
        if manifest.copy_id != copy_id:
            raise BackupError(Problem.DAMAGED, "manifest.json")
        return manifest


def exactly(chunks, size, sha256, name):
    """Pass the pieces on, and raise in place of the last one if they are not as expected."""
    digest, seen, waiting = hashlib.sha256(), 0, None
    for chunk in chunks:
        if waiting is not None:
            yield waiting
        digest.update(chunk)
        seen += len(chunk)
        waiting = chunk
    if seen != size or digest.hexdigest() != sha256:
        raise BackupError(Problem.DAMAGED, name)
    if waiting is not None:
        yield waiting
