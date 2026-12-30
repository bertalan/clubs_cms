"""
The copies on this server with an earlier name of the site.

With a new address or another database the site has a new name (``installation.py``) and no
longer touches the folder of the earlier one. Those copies are whole databases that nobody
encrypts, so the admin and the command line show them, and a superuser can delete them.
Never the site by itself: they may be the only good ones, or the ones of another site.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from django.utils import timezone

from apps.core.backups import cleaning, installation, places
from apps.core.backups.destinations.local import disk_errors
from apps.core.backups.models import BackupRun, Destination
from apps.core.backups.problems import BackupError
from apps.core.backups.store import INSTALLATION, OURS, moment_of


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
    """The newest first. Nothing if the site cannot say which name is its own."""
    try:
        here, way_back = installation.name(), installation.way_back()
        names = {name for place in places.folders_of_this_server() for name in _names(place)}
        found = [_look(name, way_back) for name in names - {here}]
    except BackupError:
        return []
    return sorted(filter(None, found), key=lambda former: former.last, reverse=True)


def find(name):
    """The one with this name, if a superuser may delete it."""
    for former in listed():
        if former.installation == name and not former.has_way_back:
            return former
    raise NotThere


def delete(name):
    """Whoever calls it is ``alone``: see ``engine.py``."""
    find(name)
    for place in places.folders_of_this_server():
        cleaning.delete_all(place, name)
    BackupRun.objects.filter(
        destination=Destination.LOCAL, installation=name, state=BackupRun.State.DONE,
        deleted_at=None,
    ).update(deleted_at=timezone.now())


def _names(place):
    with disk_errors():
        if not place.folder.exists():
            return []
        return [path.name for path in place.folder.iterdir() if re.fullmatch(INSTALLATION, path.name)]


def _look(name, way_back):
    """Only what ``cleaning`` would delete counts."""
    size, copies, changed = 0, [], 0
    for place in places.folders_of_this_server():
        for item in place.list(f"{name}/"):
            path = item.name.removeprefix(f"{name}/")
            if not OURS.fullmatch(path):
                continue
            size += item.size
            with disk_errors():
                changed = max(changed, (place.folder / item.name).stat().st_mtime)
            if path.endswith("/manifest.json"):
                copies.append(path.split("/")[1])
    if not changed:
        return None
    last = moment_of(max(copies)) if copies else datetime.fromtimestamp(changed, UTC)
    return Former(name, len(copies), last, size, way_back in copies)
