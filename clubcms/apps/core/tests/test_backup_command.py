"""The copies from the command line, also on a new server."""

import os
import shutil
from collections import namedtuple
from contextlib import contextmanager
from io import StringIO

import psycopg
import pytest
from django.core.management import CommandError, call_command
from django.db import connections

from apps.core import locks
from apps.core.backups import (
    database, engine, files, installation, places, recovery_key, restore,
)
from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import backups_folder
from apps.core.management.commands import backups
from apps.core.tests.backup_fixtures import (  # noqa: F401
    FILES, RECOVERY_KEY, cloud, service, site,
)
from apps.core.tests.fake_s3 import BUCKET, KEY_ID, REGION, SECRET
from apps.core.tests.test_backup_restore import (  # noqa: F401
    another_server, empty_site, names, new, old, on_disk, rows,
)
from apps.members.models import ClubUser

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def not_a_terminal(monkeypatch):
    """Nobody answers, and the owner of the test folders is root, as this process."""
    for name in backups.VARIABLES.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(backups.sys.stdin, "isatty", lambda: False, raising=False)


def run(*args):
    out = StringIO()
    call_command("backups", *args, stdout=out)
    return out.getvalue()


def fails(*args):
    with pytest.raises(CommandError) as error:
        run(*args)
    return str(error.value)


def breaks(error, *args):
    """What the command writes before it stops with this error."""
    out = StringIO()
    with pytest.raises(error):
        call_command("backups", *args, stdout=out)
    return out.getvalue()


@contextmanager
def somebody_connected(using):
    values = connections[using].settings_dict
    with psycopg.connect(
        host=values["HOST"], port=values["PORT"], user=values["USER"],
        password=values["PASSWORD"], dbname=values["NAME"], autocommit=True,
    ) as other:
        yield other


def in_the_cloud(service, **changes):  # noqa: F811
    values = {
        "endpoint": service.endpoint, "region": REGION, "bucket": BUCKET, "folder": "club",
        "key-id": KEY_ID, **changes,
    }
    return ["--from", "s3", *(f"--{name}={value}" for name, value in values.items())]


# ── The copies of the server ───────────────────────────────────────────────


def test_the_copies_of_the_server(old):  # noqa: F811
    assert run("list") == "No copies here.\n"
    assert "no copy with this name" in fails("check", "latest")

    first = engine.make_copy(places.local_store(), using=old).manifest.copy_id
    second = engine.make_copy(places.local_store(), using=old).manifest.copy_id

    lines = run("list").splitlines()
    assert [line.split()[0] for line in lines] == [second, first]
    assert "not encrypted" in lines[0]
    assert run("list", "--from", "server").splitlines() == lines
    assert f"{second} is whole" in run("check", "latest")
    assert f"{first} is whole" in run("check", first)

    store = places.local_store()
    photo = max(store.sizes("files/"), key=store.sizes().get)
    (store.destination.folder / store.folder / photo).write_bytes(b"?")
    assert "1 files are missing or damaged" in fails("check", first)


def test_without_apply_nothing_changes(old, site):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    ClubUser(username="later", email="later@example.com").save(using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    before, files = rows(old), on_disk(site)

    text = run("restore", "latest", "--database", old)

    assert "Nothing has changed. Add --apply" in text
    assert "0 to add, 1 to replace, 4 already right, 0 only here" in text
    assert rows(old) == before and on_disk(site) == files


def test_a_restore_keeps_a_way_back(old, site):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    BackupRun(state="running", destination="local").save(using=old)
    ClubUser(username="later", email="later@example.com").save(using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")

    text = run("restore", "latest", "--apply", "--database", old)

    assert names(old) == ["rider1", "rider2"]
    assert on_disk(site) == FILES
    assert installation.is_paused()
    assert not BackupRun.objects.using(old).filter(state="running").exists()

    (safety,) = places.safety_store().copies()
    assert way_back(safety, old) in text
    run("restore", safety, "--from", "before-restore", "--apply", "--database", old)
    assert names(old) == ["later", "rider1", "rider2"]
    assert (site / "media/documents/statute.pdf").read_bytes() == b"changed"


def way_back(safety, using):
    return f"backups restore {safety} --from before-restore --apply --database {using}"


@pytest.mark.parametrize("moment", ["files", "migrate", "interrupted", "keys"])
def test_after_the_database_a_failure_leaves_a_way_back(old, site, monkeypatch, moment):  # noqa: F811
    """The site is half of the copy and half of before, but it makes no copy by itself."""
    BackupSettings(pk=1, frequency="weekly", destination="s3", s3_bucket="real").save(using=old)
    engine.make_copy(places.local_store(), using=old)
    ClubUser(username="later", email="later@example.com").save(using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")

    def broken(*args, **options):
        raise KeyboardInterrupt if moment == "interrupted" else RuntimeError("broken")

    def replace(source, target, original=os.replace):
        return broken() if files.WAITING.fullmatch(os.path.basename(source)) else original(source, target)

    with monkeypatch.context() as patch:
        if moment == "files":
            patch.setattr(os, "replace", replace)
        elif moment == "keys":
            patch.setattr(BackupSettings, "save", broken)
        else:
            patch.setattr(restore, "call_command", broken)
        error = KeyboardInterrupt if moment == "interrupted" else RuntimeError
        text = breaks(error, "restore", "latest", "--from", "server", "--apply", "--database", old)

    assert names(old) == ["rider1", "rider2"]
    assert installation.is_paused()
    (safety,) = places.safety_store().copies()
    # Once when it was made, for a server that stops here, and once at the end.
    assert text.count(way_back(safety, old)) == 2
    assert "Do not start the site" in text and "Nothing has changed" not in text

    run("restore", safety, "--from", "before-restore", "--apply", "--database", old)
    assert names(old) == ["later", "rider1", "rider2"]
    assert (site / "media/documents/statute.pdf").read_bytes() == b"changed"
    assert BackupSettings.objects.using(old).get().frequency == "weekly"


def test_a_failure_before_the_database_says_that_nothing_has_changed(old, site, monkeypatch):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    before = rows(old)

    def broken(*args, **options):
        raise BackupError(Problem.OTHER, "psql")

    monkeypatch.setattr(database, "load", broken)
    text = breaks(CommandError, "restore", "latest", "--apply", "--database", old)

    (safety,) = places.safety_store().copies()
    assert text.count(way_back(safety, old)) == 2
    assert "Nothing has changed" in text and "Do not start the site" not in text
    assert rows(old) == before and not installation.is_paused()


@pytest.mark.parametrize("moment", ["before the copy of the site", "after it"])
def test_a_second_failure_does_not_say_that_the_site_is_fine(old, site, monkeypatch, moment):  # noqa: F811
    """The first attempt stopped in the middle, and the second one before it changed anything."""
    engine.make_copy(places.local_store(), using=old)

    def broken(*args, **options):
        raise BackupError(Problem.OTHER, "psql")

    with monkeypatch.context() as patch:
        patch.setattr(restore, "call_command", broken)
        breaks(CommandError, "restore", "latest", "--from", "server", "--apply", "--database", old)
    (first,) = places.safety_store().copies()
    half = rows(old)

    name = "fetch_database" if moment.startswith("before") else "load"
    monkeypatch.setattr(restore if name == "fetch_database" else database, name, broken)
    text = breaks(
        CommandError, "restore", "latest", "--from", "server", "--apply", "--database", old
    )

    assert rows(old) == half
    assert "the site is as it was before" not in text
    assert "This attempt has changed nothing" in text and "do not start the site" in text
    assert way_back(first, old) in text


def test_a_failure_after_a_good_restore_says_both_cases(old, site, monkeypatch):  # noqa: F811
    """The copies are paused also after a restore that worked, so the command cannot know."""
    engine.make_copy(places.local_store(), using=old)
    run("restore", "latest", "--apply", "--database", old)

    def broken(*args, **options):
        raise BackupError(Problem.OTHER, "psql")

    monkeypatch.setattr(database, "load", broken)
    text = breaks(CommandError, "restore", "latest", "--apply", "--database", old)

    assert "as the last restore left it" in text and "If that one stopped in the middle" in text


def test_the_reason_of_a_failure_is_not_lost_with_the_folder_of_the_copies(old, site, monkeypatch):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)

    def broken(*args, **options):
        raise BackupError(Problem.FULL, "psql")

    def closed():
        raise BackupError(Problem.OWNER)

    monkeypatch.setattr(restore, "fetch_database", broken)
    monkeypatch.setattr(installation, "is_paused", lambda: True)
    monkeypatch.setattr(installation, "way_back", closed)

    error = fails("restore", "latest", "--from", "server", "--apply", "--database", old)

    assert str(Problem.FULL.label) in error


@pytest.mark.parametrize("linked", ["the whole folder", "the one of the installation"])
def test_a_restore_keeps_all_the_copies_of_a_site_with_linked_folders(old, site, linked):  # noqa: F811
    """After a restore only two safety copies stay, but here the others are the ones of the site."""
    for _number in range(4):
        engine.make_copy(places.local_store(), using=old)
    copies = places.local_store().copies()
    here, before = backups_folder() / "site", backups_folder() / "before-restore"
    if linked == "the whole folder":
        before.symlink_to(here)
    else:
        before.mkdir()
        (before / installation.name()).symlink_to(here / installation.name())

    errors = StringIO()
    call_command(
        "backups", "restore", copies[0], "--from", "server", "--apply", "--database", old,
        stdout=StringIO(), stderr=errors,
    )

    assert set(copies) < set(places.local_store().copies())
    assert "still there" in errors.getvalue() and "in the same folder" in errors.getvalue()


def test_a_site_without_its_images_can_be_restored(old, site):  # noqa: F811
    """The copy of the state before must not refuse an empty folder: that is why we are here."""
    engine.make_copy(places.local_store(), using=old)
    run("restore", "latest", "--apply", "--database", old)
    shutil.rmtree(site / "media")

    run("restore", "latest", "--apply", "--database", old)

    assert on_disk(site) == FILES


# ── A copy with damaged files ──────────────────────────────────────────────


@pytest.fixture()
def damaged(old, site):  # noqa: F811
    """A copy without a photo and with a wrong document. Another photo has gone from the site."""
    store = places.local_store()
    made = engine.make_copy(store, using=old).manifest
    folder = store.destination.folder / store.folder
    photo, document = (
        next(file for file in made.files if file.path.endswith(name)) for name in ("ride.jpg", "statute.pdf")
    )
    (folder / store.file_name(photo.sha256)).unlink()
    path = folder / store.file_name(document.sha256)
    path.write_bytes(b"?" * len(path.read_bytes()))
    ClubUser(username="later", email="later@example.com").save(using=old)
    shutil.rmtree(site / "media")
    return "media/original_images/ride.jpg", "media/original_images/same.jpg", "media/documents/statute.pdf"


def test_a_copy_with_damaged_files_is_refused_with_their_names(old, site, damaged):  # noqa: F811
    before, on_the_disk = rows(old), on_disk(site)

    # What is missing is seen in the list of the service, without a download.
    for options in ((), ("--apply",)):
        message = fails("restore", "latest", "--database", old, *options)
        assert damaged[0] in message and damaged[1] in message
        assert "--skip-damaged-files" in message
    # The content is seen only when it is read.
    (places.local_store().destination.folder / "x").touch()
    for name in ("ride.jpg", "same.jpg"):
        path = site / "media/original_images" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(FILES[f"media/original_images/{name}"])
    on_the_disk = on_disk(site)
    message = fails("restore", "latest", "--apply", "--database", old)
    assert damaged[2] in message and "--skip-damaged-files" in message

    assert rows(old) == before and on_disk(site) == on_the_disk


def test_the_rest_of_a_damaged_copy_can_be_restored(old, site, damaged):  # noqa: F811
    text = run("restore", "latest", "--apply", "--skip-damaged-files", "--database", old)

    assert names(old) == ["rider1", "rider2"]
    assert on_disk(site) == {name: data for name, data in FILES.items() if name not in damaged}
    ending = text.split("The site is the one of the copy")[1]
    for name in damaged:
        assert name in ending


@pytest.mark.parametrize("option", ["--no-safety-copy", ""])
def test_a_restore_on_a_disk_that_is_almost_full(old, site, monkeypatch, option):  # noqa: F811
    """The reserve is for the copies of every night: without this one there is no way back."""
    engine.make_copy(places.local_store(), using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    disk = namedtuple("disk", "total used free")
    args = [*filter(None, ["restore", "latest", "--apply", option]), "--database", old]

    monkeypatch.setattr(shutil, "disk_usage", lambda path: disk(100 * 1024**3, 0, 500 * 1024**2))
    assert "not enough free space" in fails(*args)
    assert (site / "media/documents/statute.pdf").read_bytes() == b"changed"

    monkeypatch.setattr(shutil, "disk_usage", lambda path: disk(100 * 1024**3, 0, 1024**3))
    run(*args)
    assert on_disk(site) == FILES


def test_the_state_before_a_restore_is_kept_twice(old, site):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    for _time in range(3):
        run("restore", "latest", "--apply", "--database", old)
        installation.end_pause()
    assert len(places.safety_store().copies()) == 2

    run("restore", "latest", "--apply", "--no-safety-copy", "--database", old)
    assert len(places.safety_store().copies()) == 2


# ── Copies of more than one installation ───────────────────────────────────


def test_the_site_before_the_first_restore_stays_while_the_copies_are_paused(
    old, site, monkeypatch  # noqa: F811
):
    """The command says to try again, and each attempt saves the state that the last one left."""
    engine.make_copy(places.local_store(), using=old)
    ClubUser(username="later", email="later@example.com").save(using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    again = ["restore", "latest", "--from", "server", "--apply", "--database", old]

    def broken(*args, **options):
        raise RuntimeError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(restore, "call_command", broken)
        breaks(RuntimeError, *again)
        (first,) = places.safety_store().copies()
        breaks(RuntimeError, *again)
    texts = [run(*again), run(*again), run(*again, "--no-safety-copy")]

    copies = places.safety_store().copies()
    assert len(copies) == 3 and copies[-1] == first
    for text in texts:
        assert "Before the first restore" in text
        assert way_back(first, old) in text
    run("restore", first, "--from", "before-restore", "--apply", "--database", old)
    assert "later" in names(old)
    assert (site / "media/documents/statute.pdf").read_bytes() == b"changed"

    # Somebody has decided: from now on it is a copy like the others.
    installation.end_pause()
    text = run(*again)
    assert "Before the first restore" not in text
    copies = places.safety_store().copies()
    assert len(copies) == 2 and first not in copies


@pytest.fixture()
def two_sites(old, site, settings):  # noqa: F811
    """A folder with the copies of two sites, seen from the second one. (first, second)"""
    settings.WAGTAILADMIN_BASE_URL = "https://www.example.com"
    first = engine.make_copy(places.local_store(), using=old).manifest.copy_id
    settings.WAGTAILADMIN_BASE_URL = "https://test.example.com"
    return first, engine.make_copy(places.local_store(), using=old).manifest.copy_id


def test_the_list_says_which_installation_made_each_copy(two_sites):
    *lines, explanation = run("list").partition("Old copies")[0].splitlines()

    assert [line.split()[0] for line in lines] == [two_sites[1], two_sites[0]]
    assert "More than one installation" in explanation
    assert installation.name() in lines[0] and "this site" in lines[0]
    assert "site-" in lines[1] and "this site" not in lines[1]


def test_the_latest_copy_is_the_one_of_this_site(two_sites, settings):
    first, second = two_sites
    assert f"{second} is whole" in run("check", "latest")
    settings.WAGTAILADMIN_BASE_URL = "https://www.example.com"
    assert f"{first} is whole" in run("check", "latest")

    # On a new server nobody can tell which one is the real site.
    settings.WAGTAILADMIN_BASE_URL = "https://new.example.com"
    assert "More than one installation" in fails("check", "latest")
    assert f"{first} is whole" in run("check", first)


# ── A new server ───────────────────────────────────────────────────────────


def test_a_new_server_from_the_cloud(old, new, cloud, service, settings, tmp_path, monkeypatch):  # noqa: F811
    saved = BackupSettings(
        pk=1, destination="s3", s3_bucket=BUCKET, s3_key_id="OLDKEY", s3_secret="old",
        recovery_key=recovery_key.show(RECOVERY_KEY),
    )
    saved.save(using=old)
    copy_id = engine.make_copy(cloud, using=old).manifest.copy_id
    server = another_server(settings, tmp_path)
    (server / "private").mkdir(parents=True)
    settings.SECRET_KEY = "the key of the new server " * 3
    place = in_the_cloud(service)

    assert "BACKUP_S3_SECRET" in fails("list", *place)
    monkeypatch.setenv("BACKUP_S3_SECRET", SECRET)
    # The list needs no recovery key and says which one opens each copy.
    assert run("list", *place).split()[0] == copy_id
    assert recovery_key.name_of(RECOVERY_KEY) in run("list", *place)

    assert "BACKUP_RECOVERY_KEY" in fails("restore", "latest", *place)
    monkeypatch.setenv("BACKUP_RECOVERY_KEY", "ABCD-EFGH")
    assert "a character is wrong or missing" in fails("restore", "latest", *place)
    monkeypatch.setenv("BACKUP_RECOVERY_KEY", recovery_key.show(RECOVERY_KEY[::-1]))
    assert recovery_key.name_of(RECOVERY_KEY) in fails("restore", "latest", *place)

    monkeypatch.setenv("BACKUP_RECOVERY_KEY", recovery_key.show(RECOVERY_KEY).lower())
    assert "5 to add" in run("restore", "latest", *place, "--database", new)
    assert not server.exists() or on_disk(server) == {}
    text = run("restore", "latest", *place, "--apply", "--database", new)

    assert names(new) == ["rider1", "rider2"]
    assert on_disk(server) == FILES
    assert "Saving the site as it is now" not in text  # there was none
    for secret in (SECRET, recovery_key.show(RECOVERY_KEY)):
        assert secret not in text
    # What was typed is saved with the SECRET_KEY of this server.
    values = BackupSettings.objects.using(new).get()
    assert (values.s3_key_id, values.s3_secret) == (KEY_ID, SECRET)
    assert values.recovery_key == recovery_key.show(RECOVERY_KEY)


# ── What stops a restore ───────────────────────────────────────────────────


@pytest.fixture()
def refused(old, site):  # noqa: F811
    """A restore that must stop before it changes anything."""
    copy_id = engine.make_copy(places.local_store(), using=old).manifest.copy_id
    ClubUser(username="later", email="later@example.com").save(using=old)
    before = rows(old)

    def work():
        message = fails("restore", copy_id, "--apply", "--database", old)
        assert rows(old) == before
        assert places.safety_store().copies() == []
        return message

    return work


def test_not_while_the_site_is_running(refused, old):  # noqa: F811
    with somebody_connected(old), somebody_connected(old):
        assert "in use by 2 other connections" in refused()


def test_the_site_can_start_again_during_the_download(refused, old, monkeypatch):  # noqa: F811
    """The question comes again when the files are here, just before the change."""
    fetch = restore._fetch_files
    sites = []

    def fetch_files(*args):
        fetch(*args)
        site_ = somebody_connected(old)
        site_.__enter__()
        sites.append(site_)

    monkeypatch.setattr(restore, "_fetch_files", fetch_files)
    try:
        assert "in use by 1 other connection" in refused()
    finally:
        sites[0].__exit__(None, None, None)


def test_the_way_back_has_what_was_written_during_the_download(old, site, monkeypatch):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    fetch = restore._fetch_files

    def fetch_files(*args):
        fetch(*args)
        ClubUser(username="just_now", email="now@example.com").save(using=old)

    monkeypatch.setattr(restore, "_fetch_files", fetch_files)
    run("restore", "latest", "--apply", "--database", old)
    assert names(old) == ["rider1", "rider2"]

    run("restore", "latest", "--from", "before-restore", "--apply", "--database", old)
    assert "just_now" in names(old)


def test_not_without_the_programs(refused, monkeypatch, tmp_path):
    monkeypatch.setattr(database, "missing_programs", lambda: ["psql"])

    assert "Not installed: psql" in refused()


@pytest.mark.skipif(os.geteuid() != 0, reason="the image runs the tests as root")
@pytest.mark.parametrize("args", [("list",), ("check", "latest"), ("restore", "latest")])
@pytest.mark.parametrize(
    ("whose", "uid", "name"),
    [("media", 33, "www-data"), ("private", 33, "www-data"), ("private/backups", 4321, "4321")],
)
def test_not_as_root_for_the_files_of_somebody_else(site, args, whose, uid, name):  # noqa: F811
    """Not to read either: also the list writes, and the site cannot open what root wrote."""
    before = sorted(path.name for path in site.rglob("*"))
    os.chown(site / whose, uid, uid)

    assert f"as the user of the site ({name})" in fails(*args)
    assert sorted(path.name for path in site.rglob("*")) == before


@pytest.mark.skipif(os.geteuid() != 0, reason="the image runs the tests as root")
def test_root_does_not_make_the_private_folder(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "new/private"

    assert "as the user of the site, not as root" in fails("list")
    assert not (tmp_path / "new").exists()


def test_not_while_a_copy_is_at_work(refused):
    with somebody_connected("default") as worker:
        worker.execute("SELECT pg_advisory_lock(%s)", [locks.BACKUP_RUN])

        assert "A copy is at work now" in refused()


def test_not_with_a_copy_of_a_newer_version(refused, monkeypatch):
    monkeypatch.setattr(database, "unknown_migrations", lambda migrations: [["core", "9999_new"]])

    message = refused()

    assert "A newer version of the site made this copy" in message
    assert "core.9999_new" in message
    assert "--accept-unknown-migrations" in message


def test_a_copy_with_an_app_that_the_code_has_lost_needs_an_answer(old, site):  # noqa: F811
    store = places.local_store()
    made = engine.make_copy(store, using=old).manifest
    made.migrations.append(["old_app", "0001_initial"])
    store.put_manifest(made)
    ClubUser(username="later", email="later@example.com").save(using=old)
    assert "old_app.0001_initial" in fails("restore", "latest", "--apply", "--database", old)

    run("restore", "latest", "--apply", "--accept-unknown-migrations", "--database", old)

    assert names(old) == ["rider1", "rider2"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--from", "folder"], "needs --path"),
        (["--from", "s3"], "needs --bucket and --key-id"),
        (["--from", "s3", "--bucket=b", "--key-id=k"], "needs --region"),
    ],
)
def test_an_incomplete_place_is_explained(options, message):
    assert message in fails("list", *options)


def test_no_secret_can_be_an_argument():
    parser = backups.Command().create_parser("manage.py", "backups")

    text = parser.format_help()
    for action in parser._subparsers._group_actions[0].choices.values():
        text += action.format_help()

    assert "secret" not in text.lower() and "recovery" not in text.lower()
