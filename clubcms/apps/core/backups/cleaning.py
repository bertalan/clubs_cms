"""The copies that are too old. Only files that this engine made are ever deleted."""

import logging

from apps.core.backups.destinations.local import disk_errors, is_among, reached_from
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import OURS, folder_name

logger = logging.getLogger(__name__)


def delete_old(store, current, keep, damaged=(), protected=()):
    """
    Keep the newest ``keep`` good copies, ``current`` among them. Return the others.

    ``current`` has just been checked. A copy known as damaged does not count, so it never
    takes the place of a good one. The ``protected`` ones stay too. A file goes away only
    when no copy needs it.
    """
    store.destination.check_readable(store.folder)
    sizes = store.sizes()
    copies = store.copies(sizes)
    if current not in copies:
        raise BackupError(Problem.MISSING, "manifest.json")
    good = [copy_id for copy_id in copies if copy_id not in damaged and copy_id != current]
    kept = {current, *good[: keep - 1]}
    # A damaged copy is better than nothing, and the next copy can repair its files. It goes
    # when there are enough good ones and all of them are newer.
    limit = min(kept) if len(kept) >= keep else ""
    kept |= {copy_id for copy_id in copies if copy_id in damaged and copy_id > limit}
    kept |= set(protected) & set(copies)
    old = [copy_id for copy_id in copies if copy_id not in kept]
    for copy_id in old:
        store.delete(store.manifest_name(copy_id))

    needed = set()
    for copy_id in kept:
        needed |= {store.manifest_name(copy_id), store.database_name(copy_id)}
        try:
            needed |= {store.file_name(file.sha256) for file in store.manifest(copy_id).files}
        except BackupError as error:
            if error.problem not in (Problem.DAMAGED, Problem.MISSING, Problem.NEWER):
                raise
            # Nobody knows which files it needs, so all of them stay.
            logger.warning("The list of the copy %s cannot be read: no file is deleted.", copy_id)
            needed |= {name for name in sizes if name.startswith("files/")}
    for name in sizes:
        if name not in needed:
            store.delete(name)
    return old


def check_apart(store, other):
    """
    An error if the local folder ``other`` leads to files of this store, through a link for
    example. Whoever deletes here counts only the copies of this store, and would take away
    the ones of the other.
    """
    reached = reached_from([other.folder])
    for name in store.sizes():
        with disk_errors():
            shared = is_among(store.destination.folder / store.folder / name, reached)
        if shared:
            raise BackupError(Problem.OTHER, "other copies are in the same folder")


def delete_halves(store, sizes):
    """
    Delete the databases without a list, which runs that were killed left there.

    ``delete_old`` comes only after a good copy. Without this, a server that stops every run
    would keep one more database each night. The files stay, because the next copy needs them.
    """
    for name in sizes:
        copy, _slash, part = name.rpartition("/")
        if part == "database.dump" and f"{copy}/manifest.json" not in sizes:
            store.delete(name)


def delete_all(destination, installation, key_name=""):
    """Delete what an installation made with an earlier key, or without one. First the lists."""
    folder = folder_name(installation, key_name)
    destination.check_readable(folder)
    names = [item.name.removeprefix(folder) for item in destination.list(folder)]
    ours = [name for name in names if OURS.fullmatch(name)]
    for name in sorted(ours, key=lambda name: not name.endswith("/manifest.json")):
        destination.delete(folder + name)
    return len(ours)
