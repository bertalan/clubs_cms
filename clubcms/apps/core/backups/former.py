"""
The copies on this server with an earlier name of the site.

With a new address or another database the site has a new name (``installation.py``) and no
longer touches the folder of the earlier one. Those copies are whole databases that nobody
encrypts, so the admin and the command line show them, and a superuser can delete them.
Never the site by itself: they may be the only good ones, or the ones of another site.

An earlier name can also lead to the copies in use, because somebody has linked the two
folders. Then it is not an old one: nobody sees it here, and nobody can delete it.
"""

import os
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime

from django.utils import timezone

from apps.core.backups import cleaning, installation, places
from apps.core.backups.destinations.local import disk_errors
from apps.core.backups.models import BackupRun, Destination
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import INSTALLATION, OURS, moment_of

# The site makes a few hundred folders. With so many, a link leads out of them.
TOO_MANY_FOLDERS = 20_000


class NotThere(Exception):
    """No folder with this name that somebody may delete."""


@dataclass(frozen=True)
class Former:
    installation: str
    copies: int  # 0 if it has only parts of a copy that did not finish
    last: datetime
    size: int
    has_way_back: bool  # the site before the restore, while nobody has said that it can go


def listed():
    """The newest first. Nothing if the site cannot say which copies are its own."""
    try:
        names = _names()
        in_use, way_back = _in_use() if names else set(), installation.way_back()
    except BackupError:
        return []
    found = []
    for name in names:
        with suppress(BackupError):
            found.append(_look(name, in_use, way_back))
    return sorted(filter(None, found), key=lambda former: former.last, reverse=True)


def find(name):
    """The one with this name, if a superuser may delete it. ``BackupError`` if nobody can say."""
    if name not in _names():
        raise NotThere
    _check_that_it_is_open(name)
    former = _look(name, _in_use(), installation.way_back())
    if former is None or former.has_way_back:
        raise NotThere
    return former


def delete(name):
    """Whoever calls it is ``alone``: see ``engine.py``."""
    find(name)
    for place in places.folders_of_this_server():
        cleaning.delete_all(place, name)
    BackupRun.objects.filter(
        destination=Destination.LOCAL, installation=name, state=BackupRun.State.DONE,
        deleted_at=None,
    ).update(deleted_at=timezone.now())


def _names():
    names = set()
    for place in places.folders_of_this_server():
        with disk_errors():
            if place.folder.exists():
                names |= {path.name for path in place.folder.iterdir()}
    return {name for name in names if re.fullmatch(INSTALLATION, name)} - {installation.name()}


def _check_that_it_is_open(name):
    """The engine passes over what it cannot read, and then the page would say that all is gone."""
    def fail(error):
        if not isinstance(error, FileNotFoundError):
            raise error

    with disk_errors():
        for place in places.folders_of_this_server():
            for _folder in os.walk(place.folder / name, onerror=fail):
                pass


def _in_use():
    """
    Everything that the folders of this installation lead to, by its ``_identity``: all the
    folders, and the files behind a link. A second name of a file (a hard link) is not among
    them, because the file stays when the other name goes away.
    """
    here, found = installation.name(), set()
    folders = [place.folder / here for place in places.folders_of_this_server()]
    with disk_errors():
        while folders:
            with suppress(FileNotFoundError):  # a link to nothing, or a copy just deleted
                folder = folders.pop()
                if (identity := _identity(folder)) in found:
                    continue
                found.add(identity)
                if len(found) > TOO_MANY_FOLDERS:
                    raise BackupError(Problem.OTHER, "a link out of the folder of the copies")
                for entry in list(os.scandir(folder)):
                    if entry.is_dir():  # also behind a link
                        folders.append(entry.path)
                    elif entry.is_symlink():
                        with suppress(FileNotFoundError):
                            found.add(_identity(entry.path))
    return found


def _identity(path):
    """
    The same for every path to one file or folder. The paths themselves say too little: a
    link, a mounted folder or another case of the letters are not always in the real one.
    """
    status = os.stat(path)
    return status.st_dev, status.st_ino


def _look(name, in_use, way_back):
    """Only what ``cleaning`` would delete counts. None if it is nothing, or if it is in use."""
    size, copies, changed = 0, [], 0
    for place in places.folders_of_this_server():
        for item in place.list(f"{name}/"):
            path = item.name.removeprefix(f"{name}/")
            if not OURS.fullmatch(path):
                continue
            size += item.size
            with disk_errors():
                file = place.folder / item.name
                if in_use & {_identity(file), _identity(file.parent)}:
                    return None
                changed = max(changed, file.stat().st_mtime)
            if path.endswith("/manifest.json"):
                copies.append(path.split("/")[1])
    if not changed:
        return None
    last = moment_of(max(copies)) if copies else datetime.fromtimestamp(changed, UTC)
    return Former(name, len(copies), last, size, way_back in copies)
