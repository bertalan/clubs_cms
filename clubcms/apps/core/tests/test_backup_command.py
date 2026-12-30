"""The copies from the command line, also on a new server."""

import os
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.core.backups import database, engine, installation, places, recovery_key
from apps.core.backups.models import BackupRun, BackupSettings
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
    # The connections of the tests are not the site.
    monkeypatch.setattr(database, "others_connected", lambda using="default": 0)


def run(*args):
    out = StringIO()
    call_command("backups", *args, stdout=out)
    return out.getvalue()


def fails(*args):
    with pytest.raises(CommandError) as error:
        run(*args)
    return str(error.value)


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
    settings = BackupSettings.objects.using(old).get()
    assert (settings.frequency, settings.paused_by_restore) == ("off", True)
    assert not BackupRun.objects.using(old).filter(state="running").exists()

    (safety,) = places.safety_store().copies()
    assert f"backups restore {safety} --from before-restore" in text
    run("restore", safety, "--from", "before-restore", "--apply", "--database", old)
    assert names(old) == ["later", "rider1", "rider2"]
    assert (site / "media/documents/statute.pdf").read_bytes() == b"changed"


def test_the_state_before_a_restore_is_kept_twice(old, site):  # noqa: F811
    engine.make_copy(places.local_store(), using=old)
    for _time in range(3):
        run("restore", "latest", "--apply", "--database", old)
    assert len(places.safety_store().copies()) == 2

    run("restore", "latest", "--apply", "--no-safety-copy", "--database", old)
    assert len(places.safety_store().copies()) == 2


# ── Copies of more than one installation ───────────────────────────────────


@pytest.fixture()
def two_sites(old, site, settings):  # noqa: F811
    """A folder with the copies of two sites, seen from the second one. (first, second)"""
    settings.WAGTAILADMIN_BASE_URL = "https://www.example.com"
    first = engine.make_copy(places.local_store(), using=old).manifest.copy_id
    settings.WAGTAILADMIN_BASE_URL = "https://test.example.com"
    return first, engine.make_copy(places.local_store(), using=old).manifest.copy_id


def test_the_list_says_which_installation_made_each_copy(two_sites):
    *lines, explanation = run("list").splitlines()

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


def test_not_while_the_site_is_running(refused, monkeypatch):
    monkeypatch.setattr(database, "others_connected", lambda using="default": 3)

    assert "in use by 3 other connections" in refused()


def test_the_connections_of_the_site_are_counted(old):  # noqa: F811
    import psycopg
    from django.db import connections

    values = connections[old].settings_dict
    count = "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()"
    with psycopg.connect(
        host=values["HOST"], port=values["PORT"], user=values["USER"],
        password=values["PASSWORD"], dbname=values["NAME"],
    ), connections[old].cursor() as cursor:
        cursor.execute(count, [values["NAME"]])
        assert cursor.fetchone()[0] == 1


def test_not_without_the_programs(refused, monkeypatch, tmp_path):
    monkeypatch.setattr(database, "missing_programs", lambda: ["psql"])

    assert "Not installed: psql" in refused()


def test_not_as_root_for_the_files_of_somebody_else(refused, site):  # noqa: F811
    if os.geteuid() != 0:
        pytest.skip("the image runs the tests as root")
    os.chown(site / "media", 33, 33)

    assert "as the user of the site (www-data)" in refused()


def test_not_while_a_copy_is_at_work(refused, monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def busy(_lock):
        yield False

    monkeypatch.setattr(backups, "if_free", busy)

    assert "A copy is at work now" in refused()


def test_not_with_a_copy_of_a_newer_version(refused, monkeypatch):
    monkeypatch.setattr(database, "unknown_migrations", lambda migrations: [["core", "9999_new"]])

    message = refused()

    assert "A newer version of the site made this copy" in message
    assert "core.9999_new" in message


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
