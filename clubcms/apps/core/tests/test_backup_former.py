"""The copies on this server with an earlier name of the site: whole, and not encrypted."""

import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.urls import reverse
from wagtail.models import ModelLogEntry

from apps.core import locks
from apps.core.backups import engine, former, installation, places
from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import Store, backups_folder
from apps.core.tests.backup_fixtures import (  # noqa: F401
    RECOVERY_KEY, out_of_reach, quick_dump, service, site,
)
from apps.core.tests.test_backup_admin import admin, owner, page, words  # noqa: F401
from apps.core.tests.test_backup_command import run, somebody_connected
from apps.core.tests.test_backup_jobs import copy, in_the_cloud  # noqa: F401
from apps.factories import ClubUserFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("site", "quick_dump")]

HERE, BEFORE = "https://www.club.example.com", "https://club.example.com"


@pytest.fixture()
def moved(settings):
    """
    The site has a new address. Return the name that it had, with two copies of the site
    and one made before a restore.
    """
    settings.WAGTAILADMIN_BASE_URL = BEFORE
    copy(), copy()
    engine.make_copy(places.safety_store())
    name = installation.name()
    settings.WAGTAILADMIN_BASE_URL = HERE
    return name


def everything():
    return {path.relative_to(backups_folder()).as_posix() for path in backups_folder().rglob("*")}


def of(name):
    return {path for path in everything() if name in path}


def delete_page(name):
    return reverse("backups_delete_former", args=[name])


# ── Which ones ─────────────────────────────────────────────────────────────


def test_the_copies_of_this_site_are_not_among_them():
    copy()
    engine.make_copy(places.safety_store())

    assert former.listed() == []


def test_the_earlier_name_is_listed_with_its_last_day_and_its_size(moved):
    mine = copy()
    last = BackupRun.objects.exclude(pk=mine.pk).first()

    (found,) = former.listed()

    assert (found.installation, found.copies) == (moved, 3)
    assert abs((found.last - last.created_at).total_seconds()) < 60
    files = [path for path in backups_folder().rglob("*") if moved in path.as_posix() and path.is_file()]
    assert found.size == sum(path.stat().st_size for path in files) > 0


def test_what_an_interrupted_copy_left_is_listed_too(moved):
    for path in backups_folder().rglob("manifest.json"):
        path.unlink()

    (found,) = former.listed()

    assert found.copies == 0 and found.size and found.last


def test_nothing_is_an_earlier_name_if_the_site_does_not_know_its_own(moved, monkeypatch):
    def fail():
        raise BackupError(Problem.OWNER)

    monkeypatch.setattr(installation, "name", fail)

    assert former.listed() == []


def test_other_folders_are_not_touched(moved):
    """Only folders with the name of an installation, and in them only files of the engine."""
    (backups_folder() / "site/notes").mkdir()
    (backups_folder() / "site/notes/copy.txt").write_text("mine")
    (backups_folder() / "site" / moved / "notes.txt").write_text("mine")

    former.delete(moved)

    assert former.listed() == []
    left = everything()
    assert {"site/notes/copy.txt", f"site/{moved}/notes.txt"} <= left
    assert "demo_reload_20260101_000000.sql.gz" in left
    assert not [path for path in left if path.endswith(("manifest.json", "database.dump"))]


# ── The copies in use, by another path ─────────────────────────────────────


def replace_with_link(path, target):
    if path.is_dir():
        shutil.rmtree(path)
    path.unlink(missing_ok=True)
    path.symlink_to(target)


def the_old_folder_leads_to_the_new(old, new):
    replace_with_link(old, new)


def by_a_relative_path(old, new):
    replace_with_link(old, f"../{old.parent.name}/./{new.name}")


def from_the_copies_made_before_a_restore(old, new):
    shutil.rmtree(old)
    replace_with_link(backups_folder() / "before-restore" / old.name, f"../site/{new.name}")


def by_two_links(old, new):
    elsewhere = backups_folder().parent / "elsewhere"
    elsewhere.symlink_to(new.parent)
    replace_with_link(old, elsewhere / new.name)


def by_a_folder_above(old, new):
    outside = backups_folder().parent / "outside"
    new.rename(outside)
    new.symlink_to(outside)
    replace_with_link(old, f"{outside}/copies/..")


def the_new_folder_leads_to_the_old(old, new):
    replace_with_link(new, old)


def a_folder_inside_the_new_one(old, new):
    one = next((old / "copies").iterdir())
    (new / "copies" / one.name).symlink_to(one)


def a_link_to_the_folder_above(old, new):
    (new / "all").symlink_to("..")


def one_file_of_the_new_one(old, new):
    photo = next(path for path in (new / "files").rglob("*") if path.is_file())
    replace_with_link(photo, old / photo.relative_to(new))


LINKS = [
    the_old_folder_leads_to_the_new, by_a_relative_path, from_the_copies_made_before_a_restore,
    by_two_links, by_a_folder_above, the_new_folder_leads_to_the_old, a_folder_inside_the_new_one,
    a_link_to_the_folder_above, one_file_of_the_new_one,
]


@pytest.mark.parametrize("link", LINKS)
def test_the_copies_in_use_are_not_old_ones_by_any_path(admin, moved, link):  # noqa: F811
    copy()
    folders = backups_folder() / "site"
    (old_safety,) = (backups_folder() / "before-restore").iterdir()
    shutil.rmtree(old_safety)
    link(folders / moved, folders / installation.name())
    before = contents()

    assert former.listed() == []
    with pytest.raises(former.NotThere):
        former.delete(moved)
    admin.post(delete_page(moved))

    assert contents() == before
    store = places.local_store()
    assert store.copies() and all(engine.check_copy(store, copy_id) == set() for copy_id in store.copies())


def contents():
    """Every file by every path that leads to it, one link deep."""
    return {
        path.as_posix(): path.read_bytes()
        for folder in (backups_folder(), *(backups_folder() / "site").iterdir())
        for path in folder.rglob("*") if path.is_file()
    }


def test_a_link_out_of_the_folder_of_the_copies_stops_the_search(moved, monkeypatch):
    """Nobody can say where it ends, so nothing is an old copy."""
    copy()
    assert former.listed()
    monkeypatch.setattr(former, "TOO_MANY_FOLDERS", 3)

    assert former.listed() == []
    with pytest.raises(BackupError):
        former.delete(moved)
    assert of(moved)


def test_a_link_to_nothing_is_not_in_the_way(moved):
    copy()
    (backups_folder() / "site" / installation.name() / "files/zz").symlink_to("nowhere")

    assert [found.installation for found in former.listed()] == [moved]


def test_old_copies_on_another_disk_can_go(admin, moved, tmp_path):  # noqa: F811
    """The folder with the old name is a link, but not to the copies in use."""
    mine = copy()
    old = backups_folder() / "site" / moved
    old.rename(tmp_path / "disk2")
    old.symlink_to(tmp_path / "disk2")

    text = words(admin.post(delete_page(moved), follow=True).content.decode())

    assert "The old copies are deleted" in text
    assert not list((tmp_path / "disk2").iterdir())
    assert former.listed() == []
    assert places.local_store().copies() == [mine.copy_id]


def test_two_names_of_one_file_are_not_in_the_way(moved):
    """Hard links: the file stays as long as it has a name."""
    mine = copy()
    folders = backups_folder() / "site"
    for path in (folders / installation.name() / "files").rglob("*"):
        if path.is_file():
            path.unlink()
            os.link(folders / moved / path.relative_to(folders / installation.name()), path)

    former.delete(moved)

    assert not of(moved)
    assert engine.check_copy(places.local_store(), mine.copy_id) == set()


# ── Never by themselves ────────────────────────────────────────────────────


def test_the_site_never_deletes_them_by_itself(moved):
    BackupSettings.objects.update(keep=1)
    before = of(moved)

    copy(), copy()

    assert of(moved) == before


def test_nothing_is_deleted_at_the_service(in_the_cloud, service, settings):  # noqa: F811
    settings.WAGTAILADMIN_BASE_URL = BEFORE
    copy()
    name, kept = installation.name(), dict(service.files)
    settings.WAGTAILADMIN_BASE_URL = HERE
    assert former.listed() == []

    with pytest.raises(former.NotThere):
        former.delete(name)

    assert dict(service.files) == kept


# ── The page ───────────────────────────────────────────────────────────────


def test_the_page_lists_them_and_a_superuser_deletes_them(admin, owner, moved):  # noqa: F811
    mine = copy()
    text = words(page(admin))
    assert "Old copies on this server" in text and moved in text and "3 copies" in text
    assert "at the service" not in text  # they are here

    html = admin.get(delete_page(moved)).content.decode()
    assert "3 copies" in words(html) and moved in html
    assert "has no good copy" not in words(html)
    assert of(moved)

    response = admin.post(delete_page(moved), follow=True)

    assert "The old copies are deleted" in words(response.content.decode())
    assert "Old copies on this server" not in words(response.content.decode())
    assert not of(moved)
    assert places.local_store().copies() == [mine.copy_id]
    assert not BackupRun.objects.filter(installation=moved, deleted_at=None).exists()
    mine.refresh_from_db()
    assert mine.is_good
    log = ModelLogEntry.objects.get(action="backups.delete_former")
    assert log.user == owner and log.data["installation"] == moved
    # A second click finds nothing.
    assert admin.post(delete_page(moved)).url == reverse("backups")


@pytest.mark.parametrize("method", ["get", "post"])
def test_only_superusers_delete_them(client, moved, method):
    staff = ClubUserFactory(username="staff", is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(codename="access_admin"))
    staff.user_permissions.add(*Permission.objects.filter(content_type__app_label="core"))
    before = of(moved)

    visitor = getattr(client, method)(delete_page(moved))
    client.force_login(staff)
    member = getattr(client, method)(delete_page(moved))

    assert reverse("wagtailadmin_login") in visitor.url
    assert member.url == reverse("wagtailadmin_home")
    assert of(moved) == before


def test_the_question_warns_if_there_is_no_new_copy_yet(admin, moved):  # noqa: F811
    assert "has no good copy" in words(admin.get(delete_page(moved)).content.decode())


def test_the_name_in_the_address_is_only_a_name_of_the_list(admin, moved):  # noqa: F811
    copy()
    before = everything()

    for name in (installation.name(), "site-0123456789ab", "before-restore", "..%2F..%2Fmedia"):
        assert admin.post(delete_page(name)).url == reverse("backups")

    assert everything() == before


def test_not_while_a_copy_is_at_work(admin, moved):  # noqa: F811
    before = of(moved)

    with somebody_connected("default") as worker:
        worker.execute("SELECT pg_advisory_lock(%s)", [locks.BACKUP_RUN])
        response = admin.post(delete_page(moved), follow=True)

    assert "already waiting or at work" in words(response.content.decode())
    assert of(moved) == before


def test_the_site_before_a_restore_stays_while_the_copies_are_paused(admin, moved):  # noqa: F811
    (first,) = Store(places.safety_store().destination, moved).copies()
    installation.pause(first)
    before = of(moved)

    assert former.listed()[0].has_way_back
    html = page(admin)
    assert delete_page(moved) not in html
    assert "the site as it was before the restore" in words(html)
    admin.post(delete_page(moved))
    assert of(moved) == before

    installation.end_pause()
    admin.post(delete_page(moved))
    assert not of(moved)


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


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("folder", ["", "site", "site/{}", "site/{}/files", "before-restore"])
def test_a_folder_that_closes_before_the_click_is_explained(admin, close, moved, folder, method):  # noqa: F811
    copy()
    assert delete_page(moved) in page(admin)
    before = of(moved)
    closed = backups_folder() / folder.format(moved)
    close(closed)

    response = getattr(admin, method)(delete_page(moved))

    assert response.url == reverse("backups")
    (message,) = get_messages(response.wsgi_request)
    assert "cannot open or change one of its own folders" in str(message)
    assert "Backups" in words(page(admin))
    if os.geteuid() == 65534:
        os.seteuid(0)
    closed.chmod(0o700)
    assert of(moved) == before


def test_the_page_opens_when_a_folder_of_the_copies_is_closed(admin, out_of_reach):  # noqa: F811
    assert "Old copies on this server" not in words(page(admin))


# ── The command ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("place", ["server", "before-restore"])
def test_the_command_lists_them_too(moved, place):
    text = run("list", "--from", place)

    assert re.search(rf"{moved}: 3 copies, the last of \d{{4}}-\d\d-\d\d \d\d:\d\d UTC, [\d.]+", text)
    assert "Settings > Backups" in text
    former.delete(moved)
    assert "Old copies" not in run("list", "--from", place)
