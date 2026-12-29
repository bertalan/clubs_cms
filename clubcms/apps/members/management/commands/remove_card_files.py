"""
Remove the card images that older versions wrote under MEDIA_ROOT.

QR codes and barcodes are now drawn on request (see apps/members/utils.py).
The files left in ``members/qr`` and ``members/barcode`` hold names and card
numbers and are readable without a login.

    python manage.py remove_card_files            # list only
    python manage.py remove_card_files --delete
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

FOLDERS = ("qr", "barcode")


class Command(BaseCommand):
    help = "List, or delete with --delete, the card images left in the media folder."

    def add_arguments(self, parser):
        parser.add_argument(
            "--delete",
            action="store_true",
            help="Delete the images. Without it the command only lists them.",
        )

    def handle(self, *args, **options):
        members = Path(settings.MEDIA_ROOT) / "members"
        folders = [members / name for name in FOLDERS]
        for path in [members, *folders]:
            if path.is_symlink():
                raise CommandError(f"{path} is a link. Check by hand what it holds.")
        folders = [folder for folder in folders if folder.is_dir()]
        images, others = [], []
        for folder in folders:
            for path in sorted(folder.iterdir()):
                is_image = path.suffix == ".png" and path.is_file()
                (images if is_image else others).append(path)

        for path in others:
            self.stdout.write(f"Not a card image, kept: {path}")
        if not images:
            self.stdout.write("No card images found.")
        elif not options["delete"]:
            for path in images:
                self.stdout.write(str(path))
            self.stdout.write(
                f"Found {len(images)} card images. Run with --delete to remove them."
            )
            return

        if options["delete"]:
            for path in images:
                path.unlink()
            for folder in [*folders, members]:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            if images:
                self.stdout.write(
                    self.style.SUCCESS(f"Deleted {len(images)} card images.")
                )
