"""
Check the themes against the contract in docs/themes.md. It changes nothing.

    python manage.py check_theme                  # every installed theme
    python manage.py check_theme heritage
    python manage.py check_theme path/to/folder   # also with its contrast table

It ends with an error when a theme does not pass.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.theming import contract, registry
from apps.core.theming.manifest import FILE_NAME, ManifestError


class Command(BaseCommand):
    help = "Check the themes: manifest, contrast, files and stylesheet. Read only."
    # It must work also when something else in the project is broken.
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            "themes",
            nargs="*",
            metavar="theme",
            help="Name of an installed theme, or path of a folder. Default: all.",
        )

    def handle(self, *args, **options):
        installed = registry.installed()
        folders = {theme.slug: theme.folder for theme in installed.themes.values()}
        broken = {path.parent.name: path.parent for path in installed.broken}
        wanted = options["themes"]
        if not wanted:
            chosen = [*folders.values(), *(path.parent for path in installed.broken)]
        else:
            chosen = [
                folders.get(name) or broken.get(name) or self._folder(name)
                for name in wanted
            ]
        if not chosen:
            raise CommandError("No theme is installed.")

        failed = [
            folder.name
            for folder in chosen
            if not self._check(folder, table=bool(wanted))
        ]
        if failed:
            raise CommandError(f"Not valid: {', '.join(failed)}.")

    def _folder(self, name):
        path = Path(name).resolve()
        if path.name == FILE_NAME:
            path = path.parent
        if not path.is_dir():
            raise CommandError(f"{name!r} is neither an installed theme nor a folder.")
        return path

    def _check(self, folder, table):
        try:
            theme = registry.load_installed(folder)
        except ManifestError as error:
            self.stdout.write(self.style.ERROR(f"{folder.name}: FAILED"))
            for line in error.errors:
                self.stdout.write(f"  error: {folder / FILE_NAME}: {line}")
            return False

        report = contract.check(theme)
        if report.errors:
            self.stdout.write(self.style.ERROR(f"{theme.slug}: FAILED"))
        elif report.known:
            self.stdout.write(
                self.style.WARNING(
                    f"{theme.slug}: no new problem, {len(report.known)} known ones"
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS(f"{theme.slug}: OK"))
        if table:
            for pair in report.pairs:
                self.stdout.write(
                    f"  {pair.shown_ratio:>5} of {pair.minimum:<3}  {pair}"
                )
        for line in report.errors:
            self.stdout.write(f"  error: {line}")
        for pair in report.known:
            self.stdout.write(
                f"  known: contrast, {pair}: {pair.shown_ratio}, needs {pair.minimum}"
            )
        for line in report.notes:
            self.stdout.write(f"  note: {line}")
        return not report.errors
