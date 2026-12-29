"""``remove_card_files``: clean up the card images older versions left in media."""

from io import StringIO

import pytest
from django.core.management import call_command


@pytest.fixture()
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


@pytest.fixture()
def card_files(media_root):
    files = [
        media_root / "members" / "qr" / "2026-0001.png",
        media_root / "members" / "barcode" / "2026-0001.png",
    ]
    for path in files:
        path.parent.mkdir(parents=True)
        path.write_bytes(b"png")
    return files


def run(*args):
    out = StringIO()
    call_command("remove_card_files", *args, stdout=out)
    return out.getvalue()


def test_lists_without_deleting_by_default(card_files):
    output = run()

    assert "2 card images" in output
    assert "--delete" in output
    assert all(path.exists() for path in card_files)


def test_delete_removes_images_and_empty_folders(card_files, media_root):
    output = run("--delete")

    assert "Deleted 2 card images" in output
    assert not (media_root / "members").exists()


def test_other_files_are_kept_and_reported(card_files, media_root):
    other = media_root / "members" / "qr" / "notes.txt"
    other.write_text("keep")
    sibling = media_root / "members" / "photo.png"
    sibling.write_bytes(b"png")

    output = run("--delete")

    assert other.exists()
    assert sibling.exists()
    assert "notes.txt" in output
    assert not any(path.exists() for path in card_files)


def test_links_are_not_followed(media_root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    target = outside / "2026-0001.png"
    target.write_bytes(b"png")
    (media_root / "members").mkdir()
    (media_root / "members" / "qr").symlink_to(outside)

    run("--delete")

    assert target.exists()


def test_nothing_to_do(media_root):
    assert "No card images" in run("--delete")
