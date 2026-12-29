"""``remove_card_files``: clean up the card images older versions left in media."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command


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


# Older versions only wrote ".png": a ".PNG" comes from somebody else.
@pytest.mark.parametrize("name", ["notes.txt", "scan.PNG"])
def test_other_files_are_kept_and_reported(card_files, media_root, name):
    other = media_root / "members" / "qr" / name
    other.write_text("keep")
    sibling = media_root / "members" / "photo.png"
    sibling.write_bytes(b"png")

    output = run("--delete")

    assert other.exists()
    assert sibling.exists()
    assert name in output
    assert not any(path.exists() for path in card_files)


@pytest.mark.parametrize("link", ["members", "members/qr", "members/barcode"])
def test_linked_folders_are_refused(media_root, tmp_path_factory, link):
    outside = tmp_path_factory.mktemp("outside")
    targets = [outside / "2026-0001.png", outside / "qr" / "2026-0001.png"]
    for target in targets:
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"png")
    path = media_root / link
    path.parent.mkdir(exist_ok=True)
    path.symlink_to(outside)

    with pytest.raises(CommandError, match=str(path)):
        run("--delete")

    assert all(target.exists() for target in targets)


def test_nothing_to_do(media_root):
    assert "No card images" in run("--delete")
