"""
The copies of the site from the command line: see docs/backups.md.

    python manage.py backups list
    python manage.py backups check latest
    python manage.py backups restore latest            # says what it would do
    python manage.py backups restore latest --apply    # does it

The copies are where the page of the admin says. On a new server, where nothing is saved,
--from says where they are. The two secrets are never arguments, because other programs can
see them: the command asks for them, or reads BACKUP_S3_SECRET and BACKUP_RECOVERY_KEY.
"""

import os
import pwd
import sys
from contextlib import contextmanager
from getpass import getpass
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.template.defaultfilters import filesizeformat

from apps.core.backups import (
    cleaning, database, engine, installation, places, recovery_key, restore, sources,
)
from apps.core.backups.problems import BackupError
from apps.core.locks import BACKUP_RUN, if_free

VARIABLES = {"secret key": "BACKUP_S3_SECRET", "recovery key": "BACKUP_RECOVERY_KEY"}
PLACES = ("settings", "server", "before-restore", "s3", "folder")
KEPT_BEFORE_RESTORE = 2


def ask(name):
    value = os.environ.get(VARIABLES[name], "")
    if not value:
        if not sys.stdin.isatty():
            raise CommandError(f"The {name} is needed: set {VARIABLES[name]}.")
        value = getpass(f"{name.capitalize()} (it does not show while you type): ")
    return value.strip()


class Command(BaseCommand):
    help = "List, check and restore the backup copies of the site"
    # On a new server the database is still empty.
    requires_migrations_checks = False

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        add = {
            "list": actions.add_parser("list", help="The copies, the newest first"),
            "check": actions.add_parser("check", help="Read a whole copy, as a restore does"),
            "restore": actions.add_parser("restore", help="Put a copy in place of the site"),
        }
        for name in ("check", "restore"):
            add[name].add_argument("copy", help='The name of the copy in the list, or "latest"')
        for subparser in add.values():
            subparser.add_argument(
                "--from", dest="place", choices=PLACES, default="settings",
                help="Where the copies are. Default: where the settings of the site say. "
                '"server" are the copies on this server, "before-restore" the ones that '
                'earlier restores made, "folder" needs --path.',
            )
            subparser.add_argument("--path", help="Folder with the copies")
            for option in sources.S3_OPTIONS:
                subparser.add_argument(
                    f"--{option.replace('_', '-')}", default="", help="For --from s3"
                )
        add["restore"].add_argument(
            "--apply", action="store_true",
            help="Really do it. Without it the command only says what it would do.",
        )
        add["restore"].add_argument(
            "--no-safety-copy", action="store_true",
            help="Do not save the site as it is now, for example because the disk is full.",
        )
        add["restore"].add_argument(
            "--database", default="default", help="Alias of the database to replace"
        )

    def handle(self, *args, action, **options):
        try:
            source = self._source(options)
            getattr(self, f"_{action}")(source, options)
        except sources.NoSuchCopy:
            raise CommandError("There is no copy with this name: see the list.") from None
        except sources.ManyInstallations:
            raise CommandError(
                "More than one installation made copies here, so choose one by its name: see "
                "the list."
            ) from None
        except recovery_key.NotAKey:
            raise CommandError(
                "This is not a recovery key: a character is wrong or missing."
            ) from None
        except sources.WrongKey as error:
            raise CommandError(
                f"This is not the key of this copy. The right one has the name {error}, which "
                "is on the same paper."
            ) from None
        except BackupError as error:
            detail = f" ({error.detail})" if error.detail else ""
            raise CommandError(f"{error.problem.label}{detail}") from error

    def _source(self, options):
        place = options["place"]
        if place == "server":
            return sources.on_this_server()
        if place == "before-restore":
            return sources.before_restore()
        if place == "folder":
            if not options["path"] or not Path(options["path"]).is_dir():
                raise CommandError("--from folder needs --path with an existing folder.")
            return sources.in_a_folder(options["path"], ask)
        if place == "s3":
            values = {name: options[name] for name in sources.S3_OPTIONS}
            if not (values["bucket"] and values["key_id"]):
                raise CommandError("--from s3 needs --bucket and --key-id.")
            if not (values["endpoint"] or values["region"]):
                raise CommandError("--from s3 needs --region, or --endpoint if it is not Amazon.")
            return sources.in_the_cloud(values, ask)
        return sources.from_settings(ask)

    # ── list ───────────────────────────────────────────────────────────────

    def _list(self, source, options):
        copies = source.copies()
        if not copies:
            self.stdout.write("No copies here.")
            return
        here = installation.name()
        for copy in copies:
            key = f"  key {copy.key_name}" if copy.key_name else "  not encrypted"
            self.stdout.write(
                f"{copy.copy_id}  {copy.moment:%Y-%m-%d %H:%M} UTC{key}  {copy.installation}"
                + (" (this site)" if copy.installation == here else "")
            )
        if len({copy.installation for copy in copies}) > 1:
            self.stdout.write(
                "More than one installation made these copies. The last column says which: a "
                "test server, or the site before it moved, has another name."
            )

    # ── check ──────────────────────────────────────────────────────────────

    def _check(self, source, options):
        copy = source.find(options["copy"])
        store = source.store(copy)
        with _alone():
            wrong = engine.check_copy(store, copy.copy_id)
        if wrong:
            raise CommandError(
                f"{copy.copy_id}: {len(wrong)} files are missing or damaged. The database is good."
            )
        self.stdout.write(self.style.SUCCESS(f"{copy.copy_id} is whole and can be restored."))

    # ── restore ────────────────────────────────────────────────────────────

    def _restore(self, source, options):
        using = options["database"]
        copy = source.find(options["copy"])
        store = source.store(copy)
        plan = restore.prepare(store, copy.copy_id)
        self._show(plan, using)
        if plan.unknown:
            names = ", ".join(".".join(key) for key in plan.unknown[:5])
            raise CommandError(
                "A newer version of the site made this copy. Install the version that made it, "
                f"or a newer one, and try again. Unknown migrations: {names}"
            )
        if not options["apply"]:
            self.stdout.write("Nothing has changed. Add --apply to restore this copy.")
            return
        self._check_this_server(using)
        with _alone():
            safety = self._safety_copy(using, options)
            restore.apply(store, plan, using, on_step=self._say)
            restore.finish(source.used_key, source.destination, using)
            if safety:
                cleaning.delete_old(places.safety_store(), safety, KEPT_BEFORE_RESTORE)
        self._say_what_is_next(safety)

    def _show(self, plan, using):
        manifest, database_ = plan.manifest, connections[using].settings_dict
        made_with = ", ".join(f"{name} {v}" for name, v in manifest.versions.items() if v)
        new, changed = len(plan.new), len(plan.changed)
        size = filesizeformat(sum(file.size for file in manifest.files))
        self.stdout.write(
            f"Copy {manifest.copy_id} of {manifest.site}\n"
            f"  made with: {made_with}\n"
            f"  database: {filesizeformat(manifest.database_size)}\n"
            f"  files: {len(manifest.files)}, {size}\n"
            "On this server:\n"
            f"  database {database_['NAME']} on {database_['HOST'] or 'localhost'}: "
            f"{database.table_count(using)} tables, all of them would be replaced\n"
            f"  files: {new} to add, {changed} to replace, {plan.same} already right, "
            f"{plan.extra} only here, which stay"
        )

    def _check_this_server(self, using):
        if missing := database.missing_programs():
            raise CommandError(
                f"Not installed: {', '.join(missing)}. They are in the PostgreSQL client package."
            )
        # Files of root would be out of reach for the site.
        owner = Path(settings.MEDIA_ROOT)
        while not owner.exists():
            owner = owner.parent
        if os.geteuid() == 0 and owner.stat().st_uid != 0:
            name = pwd.getpwuid(owner.stat().st_uid).pw_name
            raise CommandError(f"Run this command as the user of the site ({name}), not as root.")
        if others := database.others_connected(using):
            raise CommandError(
                f"The database is in use by {others} other connections. Stop the site and the "
                "background worker, then try again."
            )

    def _safety_copy(self, using, options):
        """The way back, if the copy turns out to be the wrong one."""
        if options["no_safety_copy"] or not database.table_count(using):
            return None
        self.stdout.write("Saving the site as it is now...")
        return engine.make_copy(places.safety_store(), using=using).manifest.copy_id

    def _say(self, step):
        self.stdout.write(
            {
                "fetch": "Fetching and checking the copy...",
                "database": "Replacing the database...",
                "files": "Moving the files...",
            }[step]
        )

    def _say_what_is_next(self, safety):
        self.stdout.write(self.style.SUCCESS("The site is the one of the copy."))
        self.stdout.write(
            "Now:\n"
            "- Start the site and the background worker. Everybody has to log in again.\n"
            "- The automatic copies are off. If this is the real site and not a test, turn them "
            "on in the admin, under Settings > Backups.\n"
            "- If this server has another SECRET_KEY, type the keys of the outside services "
            "again: see docs/operations.md."
        )
        if safety:
            self.stdout.write(
                f"- The site as it was before is in the copy {safety}. To go back: "
                f"backups restore {safety} --from before-restore"
            )


@contextmanager
def _alone():
    with if_free(BACKUP_RUN) as mine:
        if not mine:
            raise CommandError("A copy is at work now. Try again when it has finished.")
        yield
