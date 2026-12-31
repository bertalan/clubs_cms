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
from contextlib import contextmanager, suppress
from getpass import getpass
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.template.defaultfilters import filesizeformat, pluralize

from apps.core.backups import (
    cleaning, database, engine, former, installation, places, recovery_key, restore, sources,
)
from apps.core.backups.problems import BackupError
from apps.core.backups.store import backups_folder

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
            "--skip-damaged-files", action="store_true",
            help="If some files of the copy are missing or damaged, restore all the rest.",
        )
        add["restore"].add_argument(
            "--accept-unknown-migrations", action="store_true",
            help="Only if the code here is newer than the copy, and has lost an app since then.",
        )
        add["restore"].add_argument(
            "--database", default="default", help="Alias of the database to replace"
        )

    def handle(self, *args, action, **options):
        self._refuse_root()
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
        except restore.DamagedFiles as error:
            raise CommandError(
                f"{len(error.files)} files of this copy are missing or damaged:\n"
                f"{_paths(error.files)}\nChoose another copy, or add --skip-damaged-files to "
                "restore all the rest."
            ) from None
        except database.TooFewLocks as error:
            raise CommandError(str(error)) from None
        except BackupError as error:
            detail = f" ({error.detail})" if error.detail else ""
            raise CommandError(f"{error.problem.label}{detail}") from error

    def _refuse_root(self):
        """The site cannot open what root writes, and also the list writes something."""
        if os.geteuid() != 0:
            return
        private = Path(settings.PRIVATE_MEDIA_ROOT)
        for folder in (Path(settings.MEDIA_ROOT), private, backups_folder()):
            if folder.exists() and (owner := folder.stat().st_uid):
                try:
                    name = pwd.getpwuid(owner).pw_name
                except KeyError:  # a user of another machine, or of the server around a container
                    name = owner
                raise CommandError(
                    f"Run this command as the user of the site ({name}), not as root."
                )
        if not private.exists():
            raise CommandError(
                "Run this command as the user of the site, not as root. If the site itself runs "
                f"as root, make the folder {private} first."
            )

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
        self._list_copies(source.copies())
        if formers := former.listed():
            self.stdout.write(
                "Old copies on this server, from when the site had another address or another "
                "database. The site never deletes them. A superuser can, in the admin, under "
                "Settings > Backups:"
            )
        for found in formers:
            self.stdout.write(
                f"  {found.installation}: {found.copies} cop{pluralize(found.copies, 'y,ies')}, "
                f"the last of {found.last:%Y-%m-%d %H:%M} UTC, {filesizeformat(found.size)}"
                if found.copies else
                f"  {found.installation}: parts of a copy that did not finish, "
                f"{filesizeformat(found.size)}"
            )

    def _list_copies(self, copies):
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
        if plan.unknown and not options["accept_unknown_migrations"]:
            names = ", ".join(".".join(key) for key in plan.unknown[:5])
            raise CommandError(
                "A newer version of the site made this copy. Install the version that made it, "
                f"or a newer one, and try again. Unknown migrations: {names}. If the code here "
                "is already newer than the copy, and these belong to something that it does not "
                "have any more, add --accept-unknown-migrations."
            )
        plan.unknown = []
        plan.skip_damaged = options["skip_damaged_files"]
        if plan.damaged and not plan.skip_damaged:
            raise restore.DamagedFiles(plan.damaged)
        if not options["apply"]:
            self.stdout.write("Nothing has changed. Add --apply to restore this copy.")
            return
        self._check_this_server(using)
        with _alone():
            self._replace(source, store, plan, options)
        self._say_what_is_next(plan)

    def _replace(self, source, store, plan, options):
        using = options["database"]
        self.way_back, self.changed = "", False

        def before():
            # The site may have started in the meantime, and it may have new content.
            self._check_that_nobody_is_connected(using)
            safety = self._safety_copy(using, options)
            self._check_that_nobody_is_connected(using)
            return safety

        try:
            safety = restore.apply(store, plan, using, on_step=self._say, before=before)
            restore.finish(source.used_key, source.destination, using)
        except BaseException:
            self._say_how_things_are(using)
            raise
        if safety:
            try:
                store = places.safety_store()
                cleaning.check_apart(store, places.local_store().destination)
                cleaning.delete_old(
                    store, safety, KEPT_BEFORE_RESTORE, protected={installation.way_back()}
                )
            except BackupError as error:
                self.stderr.write(f"The older copies made before a restore are still there: {error}")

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
        self._check_that_nobody_is_connected(using)

    def _check_that_nobody_is_connected(self, using):
        if others := database.others_connected(using):
            raise CommandError(
                f"The database is in use by {others} other connection{pluralize(others)}. Stop "
                "the site and the background worker, then try again."
            )

    def _safety_copy(self, using, options):
        """The way back, if the copy turns out to be the wrong one."""
        safety = None
        if not options["no_safety_copy"] and database.table_count(using):
            self.stdout.write("Saving the site as it is now...")
            # Without its images too: they can be the reason for the restore.
            made = engine.make_copy(places.safety_store(), using=using, allow_no_media=True)
            safety = made.manifest.copy_id
        self.way_back = self._ways_back(safety, using)
        if self.way_back:
            self.stdout.write(self.way_back)
        return safety

    def _ways_back(self, safety, using):
        def command(copy_id):
            alias = "" if using == "default" else f" --database {using}"
            return (
                f"  python manage.py backups restore {copy_id} --from before-restore --apply{alias}"
            )

        lines = []
        if safety:
            lines += [
                f"The site as it was before this restore is in the copy {safety}. To go back:",
                command(safety),
            ]
        first = installation.way_back()
        if first and any(copy.copy_id == first for copy in sources.before_restore().copies()):
            lines += [
                f"Before the first restore it was as in the copy {first}, which stays while the "
                "copies are paused. To go back to that:",
                command(first),
            ]
        return "\n".join(lines)

    def _say(self, step):
        if step == "commit":
            self.changed = True
            return
        self.stdout.write(
            {
                "fetch": "Fetching and checking the copy...",
                "database": "Replacing the database...",
                "files": "Moving the files...",
            }[step]
        )

    def _say_how_things_are(self, using):
        """After an error. The reason comes last, from who called."""
        if self.changed:
            self.stdout.write(
                "Do not start the site: the restore has stopped in the middle, so the database "
                "can be the one of the copy and some files not yet. When the reason below is "
                "solved, run the same command again, or go back.\n"
                "The site makes no copies until a superuser says that it is the real one."
            )
        elif installation.is_paused():
            # From an earlier restore. It can have stopped in the middle, and nothing says so.
            self.stdout.write(
                "This attempt has changed nothing: the site is as the last restore left it. If "
                "that one stopped in the middle, do not start the site: when the reason below "
                "is solved, run the same command again, or go back."
            )
            if not self.way_back:
                with suppress(BackupError):  # the reason below matters more
                    self.way_back = self._ways_back(None, using)
        else:
            self.stdout.write("Nothing has changed: the site is as it was before.")
        if self.way_back:
            self.stdout.write(self.way_back)
        elif self.changed:
            self.stdout.write("There is no copy of the site as it was before.")

    def _say_what_is_next(self, plan):
        self.stdout.write(self.style.SUCCESS("The site is the one of the copy."))
        if plan.damaged:
            self.stdout.write(
                f"{len(plan.damaged)} files were missing or damaged in the copy. They are as they "
                f"were on this server, or they are not there:\n{_paths(plan.damaged)}"
            )
        self.stdout.write(
            "Now:\n"
            "- Start the site and the background worker. Everybody has to log in again.\n"
            "- The site makes no copies for now. If it is the real one and not a test, a "
            "superuser says so in the admin, under Settings > Backups.\n"
            "- If this server has another SECRET_KEY, type the keys of the outside services "
            "again: see docs/operations.md."
        )
        if self.way_back:
            self.stdout.write(self.way_back)


def _paths(files):
    return "\n".join(f"  {file.root}/{file.path}" for file in files)


@contextmanager
def _alone():
    with engine.alone() as mine:
        if not mine:
            raise CommandError("A copy is at work now. Try again when it has finished.")
        yield
