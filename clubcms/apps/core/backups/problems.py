"""What can go wrong with a copy, in words for who runs the site."""

from django.db import models
from django.utils.translation import gettext_lazy as _


class Problem(models.TextChoices):
    # On this server
    DISK = "disk", _("There is not enough free space on the disk of the server.")
    DUMP = "dump", _("The database could not be saved.")
    FILES = "files", _("Some files of the site could not be read.")
    EMPTY = "empty", _(
        "The folder of the images and the documents is empty, but the last copy has files "
        "in it. Check that its disk is connected."
    )
    KEYS = "keys", _(
        "The site cannot read the keys saved on this page, because the SECRET_KEY of the "
        "server has changed. Type the secret key again and create a new recovery key."
    )
    NOT_READY = "not_ready", _("The settings of the cloud storage are not complete.")
    SLOW = "slow", _(
        "The copy took too long and was stopped. The files already sent stay there, so the "
        "next copy goes on from that point."
    )
    STOPPED = "stopped", _("The work was interrupted, for example by a restart of the server.")
    LATE = "late", _(
        "The background worker did not start within an hour, so no copy was made. Check "
        "that it is running, then try again."
    )
    OWNER = "owner", _(
        "The site cannot open or change one of its own folders on the server. Usually a "
        "command typed as root made it, so it belongs to root. The person who runs the "
        "server can give it back to the site: see docs/backups.md."
    )
    OTHER = "other", _("Something unexpected happened.")

    # At the service
    UNREACHABLE = "unreachable", _("The service did not answer.")
    REFUSED = "refused", _("The service does not accept the key ID or the secret key.")
    NOT_ALLOWED = "not_allowed", _(
        "The key does not have all the permissions: it must list, read, write and delete "
        "the files of the bucket."
    )
    NO_BUCKET = "no_bucket", _("The service has no bucket with this name.")
    REGION = "region", _("The bucket is in another region.")
    CLOCK = "clock", _("The clock of this server is wrong, so the service refuses it.")
    FULL = "full", _("The storage has no more space.")
    ANSWER = "answer", _("The service gave an answer that the site does not understand.")

    # In the copy
    MISSING = "missing", _("A part of the copy is missing.")
    DAMAGED = "damaged", _("A part of the copy is damaged, or the recovery key is not the right one.")
    NEWER = "newer", _("A newer version of the site made this copy.")


class BackupError(Exception):
    """
    ``detail`` goes in the log and on the page of the administrators: never a key, never
    the text of an answer.
    """

    def __init__(self, problem, detail=""):
        super().__init__(f"{problem.value}: {detail}" if detail else problem.value)
        self.problem = problem
        self.detail = detail
