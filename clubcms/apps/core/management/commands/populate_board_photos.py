"""
Management command to populate BoardPage members with portrait photos.

Downloads demo portraits, imports them as Wagtail images, and attaches them
to each member in the team_grid block of the BoardPage.

Usage:
    python manage.py populate_board_photos            # lists the photos to attach
    python manage.py populate_board_photos --apply    # downloads and attaches them
"""

import json
import os
import tempfile
import urllib.request

from django.core.files.images import ImageFile
from django.core.management.base import BaseCommand

from wagtail.images.models import Image

from apps.website.models import BoardPage


# Portrait URLs from randomuser.me — royalty-free demo portraits
PORTRAITS = [
    {
        "name": "Roberto Colombo",
        "url": "https://randomuser.me/api/portraits/men/32.jpg",
        "filename": "roberto_colombo.jpg",
    },
    {
        "name": "Francesca Moretti",
        "url": "https://randomuser.me/api/portraits/women/44.jpg",
        "filename": "francesca_moretti.jpg",
    },
    {
        "name": "Luca Bernardi",
        "url": "https://randomuser.me/api/portraits/men/52.jpg",
        "filename": "luca_bernardi.jpg",
    },
    {
        "name": "Chiara Fontana",
        "url": "https://randomuser.me/api/portraits/women/65.jpg",
        "filename": "chiara_fontana.jpg",
    },
    {
        "name": "Davide Marchetti",
        "url": "https://randomuser.me/api/portraits/men/75.jpg",
        "filename": "davide_marchetti.jpg",
    },
    {
        "name": "Elena Rizzo",
        "url": "https://randomuser.me/api/portraits/women/68.jpg",
        "filename": "elena_rizzo.jpg",
    },
]


class Command(BaseCommand):
    help = "Download portrait photos and attach them to BoardPage team members."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Really do it. Without it the command only lists what it would do.",
        )

    def handle(self, *args, **options):
        board = BoardPage.objects.live().first()
        if not board:
            self.stderr.write(self.style.ERROR("No published BoardPage found."))
            return

        if not options["apply"]:
            self._show_plan(board)
            return

        # Build a lookup: member name → Wagtail Image pk
        photo_map = {}
        for entry in PORTRAITS:
            name = entry["name"]
            filename = entry["filename"]

            # Skip if image already imported
            existing = Image.objects.filter(title=name).first()
            if existing:
                self.stdout.write(f"  Image for {name} already exists (pk={existing.pk}).")
                photo_map[name] = existing.pk
                continue

            # Download portrait to a temp file
            self.stdout.write(f"  Downloading portrait for {name}…")
            try:
                tmp_path = os.path.join(tempfile.gettempdir(), filename)
                urllib.request.urlretrieve(entry["url"], tmp_path)
            except Exception as exc:
                self.stderr.write(self.style.WARNING(f"  ⚠ Download failed for {name}: {exc}"))
                continue

            # Create Wagtail Image
            with open(tmp_path, "rb") as f:
                image = Image(title=name)
                image.file.save(filename, ImageFile(f), save=True)
                photo_map[name] = image.pk
                self.stdout.write(self.style.SUCCESS(f"  ✓ Imported image for {name} (pk={image.pk})"))

            # Cleanup temp file
            os.remove(tmp_path)

        if not photo_map:
            self.stderr.write(self.style.ERROR("No images were imported. Aborting."))
            return

        # ----------------------------------------------------------------
        # Rebuild the body StreamField data with photo references
        # ----------------------------------------------------------------
        # Convert to a plain Python list to allow JSON serialisation
        raw_data = json.loads(json.dumps(
            list(board.body.raw_data) if hasattr(board.body, "raw_data") else list(board.body.stream_data),
            default=str,
        ))
        updated = False

        for block in raw_data:
            if block["type"] != "team_grid":
                continue
            for member in block["value"]["members"]:
                member_name = member.get("name", "")
                if member_name in photo_map and not member.get("photo"):
                    member["photo"] = photo_map[member_name]
                    updated = True
                    self.stdout.write(f"  Attached photo to {member_name}")

        if not updated:
            self.stdout.write("  All members already have photos. Nothing to update.")
            return

        # Save the updated body
        board.body = json.dumps(raw_data)
        board.save()
        board.save_revision().publish()
        self.stdout.write(self.style.SUCCESS("✓ BoardPage updated and published with member photos."))

    def _show_plan(self, board):
        """The members that would get a photo. It only reads."""
        without_photo = {
            member.get("name")
            for block in board.body.raw_data
            if block["type"] == "team_grid"
            for member in block["value"]["members"]
            if not member.get("photo")
        }
        names = [entry["name"] for entry in PORTRAITS if entry["name"] in without_photo]
        if not names:
            self.stdout.write("Nothing to do: no member of the demo is without a photo.")
            return
        there = set(Image.objects.filter(title__in=names).values_list("title", flat=True))
        for name in names:
            action = "attach the photo" if name in there else "download and attach a photo"
            self.stdout.write(f"Would {action}: {name}")
        self.stdout.write("Nothing was changed. To do it, run the command again with --apply.")
