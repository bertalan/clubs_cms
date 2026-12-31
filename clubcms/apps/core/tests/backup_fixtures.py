"""A site with a few files, and the places where its copies go."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from apps.core.backups import database
from apps.core.backups.destinations.local import LocalFolder
from apps.core.backups.destinations.s3 import S3
from apps.core.backups.store import Store, backups_folder
from apps.core.tests.fake_s3 import BUCKET, KEY_ID, REGION, SECRET, FakeS3

RECOVERY_KEY = bytes(range(20))
INSTALLATION = "site-00112233aabb"
FILES = {
    "media/original_images/ride.jpg": b"a photo of the ride" * 1000,
    "media/original_images/same.jpg": b"a photo of the ride" * 1000,
    "media/documents/statute.pdf": b"statute",
    "media/empty.txt": b"",
    "private/photo_uploads/w\u00e0iting.jpg": b"a photo that waits",
}


@pytest.fixture()
def site(settings, tmp_path):
    """The folder with ``media`` and ``private``, the two roots of the files."""
    settings.MEDIA_ROOT = tmp_path / "site/media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "site/private"
    for name, content in FILES.items():
        path = tmp_path / "site" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    # What demo/reload.py leaves there is not part of the copies.
    backups_folder().mkdir()
    (backups_folder() / "demo_reload_20260101_000000.sql.gz").write_bytes(b"old")
    return tmp_path / "site"


@pytest.fixture(params=["folder", "number"])
def out_of_reach(request, settings):
    """
    The folder of the backups, or only the file with the number, is of another user: a
    command typed as root made it. Root can open everything, so a test run by root goes on
    as nobody, in a folder of its own because the ones of pytest are closed to the others.
    """
    home = Path(tempfile.mkdtemp())
    home.chmod(0o755)
    settings.MEDIA_ROOT, settings.PRIVATE_MEDIA_ROOT = home / "media", home / "private"
    settings.MEDIA_ROOT.mkdir()
    backups_folder().mkdir(parents=True)
    number = backups_folder() / "installation"
    number.write_text("0" * 32)
    closed = number if request.param == "number" else backups_folder()
    closed.chmod(0)
    is_root = os.geteuid() == 0
    if is_root:
        if request.param == "number":
            os.chown(backups_folder(), 65534, 65534)
        os.seteuid(65534)

    def give_back():
        if is_root:
            os.seteuid(0)
        closed.chmod(0o700)

    yield give_back
    give_back()
    shutil.rmtree(home)


@pytest.fixture()
def home(settings):
    """The files of the site in a folder that also another user can reach."""
    home = Path(tempfile.mkdtemp())
    home.chmod(0o755)
    shutil.copytree(settings.MEDIA_ROOT, home / "media")
    settings.MEDIA_ROOT, settings.PRIVATE_MEDIA_ROOT = home / "media", home / "private"
    yield home
    shutil.rmtree(home)


@pytest.fixture()
def close(home):
    """
    Close a folder to the site while it is running, as a command typed as root does. Root can
    open everything, so a test run by root goes on as nobody.
    """
    closed, is_root = [], os.geteuid() == 0

    def close(folder):
        for path in (home, *home.rglob("*")):
            if is_root:
                os.chown(path, 65534, 65534)
        closed.append(folder)
        folder.chmod(0)
        if is_root:
            os.seteuid(65534)

    yield close
    if is_root:
        os.seteuid(0)
    for folder in closed:
        folder.chmod(0o700)


@pytest.fixture()
def quick_dump(monkeypatch):
    """A database of a few bytes. The real one has its own tests."""

    def dump(path, using="default", deadline=None):
        path.write_bytes(b"the database" * 1000)

    monkeypatch.setattr(database, "dump", dump)
    monkeypatch.setattr(database, "check", lambda path, problem=None: None)


@pytest.fixture()
def service():
    service = FakeS3()
    yield service
    service.close()


def s3_place(service, **changes):
    values = {
        "endpoint": service.endpoint, "region": REGION, "bucket": BUCKET,
        "folder": "club", "key_id": KEY_ID, "secret": SECRET, "waits": (0, 0),
    }
    return S3(**{**values, **changes})


@pytest.fixture()
def cloud(service):
    return Store(s3_place(service), INSTALLATION, RECOVERY_KEY)


@pytest.fixture()
def local(tmp_path):
    return Store(LocalFolder(tmp_path / "copies"), INSTALLATION)


@pytest.fixture(params=["local", "cloud"])
def store(request):
    return request.getfixturevalue(request.param)
