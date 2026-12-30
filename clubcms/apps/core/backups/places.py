"""From the settings to the store where the copies are."""

from urllib.parse import urlsplit

from apps.core.backups import installation, recovery_key
from apps.core.backups.destinations.local import LocalFolder
from apps.core.backups.destinations.s3 import S3
from apps.core.backups.models import Destination
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import Store, backups_folder
from apps.core.secret_field import is_unreadable


def local_store():
    return Store(LocalFolder(backups_folder() / "site"), installation.name())


def safety_store():
    """The state of the site just before a restore. Apart, or the next copies delete it."""
    return Store(LocalFolder(backups_folder() / "before-restore"), installation.name())


def s3(settings, **options):
    if is_unreadable(settings.s3_secret):
        raise BackupError(Problem.KEYS, "secret key")
    if not (settings.s3_bucket and settings.s3_key_id and settings.s3_secret):
        raise BackupError(Problem.NOT_READY)
    return S3(
        endpoint=settings.s3_endpoint, region=settings.s3_region, bucket=settings.s3_bucket,
        folder=settings.s3_folder, key_id=settings.s3_key_id, secret=settings.s3_secret,
        **options,
    )


def saved_key(settings):
    """The recovery key in use, or None. ``Problem.KEYS`` if this server cannot read it."""
    if is_unreadable(settings.recovery_key):
        raise BackupError(Problem.KEYS, "recovery key")
    return recovery_key.read(settings.recovery_key) if settings.recovery_key else None


def current_store(settings):
    if settings.destination == Destination.LOCAL:
        return local_store()
    return Store(s3(settings), installation.name(), saved_key(settings))


def place_of(settings):
    """
    {field of ``BackupRun``: value}. Two copies with the same values are in one store.
    It never fails: the page shows it also when the keys cannot be read.
    """
    try:
        mine = installation.name()
    except BackupError:
        mine = ""
    if settings.destination == Destination.LOCAL:
        return {
            "destination": Destination.LOCAL, "place": "", "key_name": "", "installation": mine,
        }
    host = urlsplit(settings.s3_endpoint).netloc or f"s3.{settings.s3_region}.amazonaws.com"
    place = "/".join(filter(None, [host, settings.s3_bucket, settings.s3_folder.strip("/")]))
    try:
        key = saved_key(settings)
    except (BackupError, recovery_key.NotAKey):
        key = None
    return {
        "destination": Destination.S3,
        "place": place,
        "key_name": recovery_key.name_of(key) if key else "",
        "installation": mine,
    }
