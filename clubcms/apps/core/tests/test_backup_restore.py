"""From one site to another: real databases, made for these tests and deleted after them."""

import errno
import os
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from django.core.management import call_command
from django.db import OperationalError, connection, connections, transaction
from psycopg import sql

from apps.core.backups import database, engine, files, installation, restore
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import Store
from apps.core.tests.backup_fixtures import (  # noqa: F401
    FILES, INSTALLATION, RECOVERY_KEY, cloud, local, s3_place, service, site, store,
)
from apps.members.models import ClubUser

pytestmark = pytest.mark.django_db


@contextmanager
def another_database(name, content=None, owner=None):
    """
    An alias for a new database of the test server, empty or with this copy inside. With
    ``owner`` it belongs to a new user, who can do nothing more on the server.
    """
    values = connection.settings_dict
    full_name = f"{values['NAME']}_{name}"
    server = {"host": values["HOST"], "port": values["PORT"], "user": values["USER"],
              "password": values["PASSWORD"], "dbname": "postgres", "autocommit": True}

    def drop(cursor):
        cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
            sql.Identifier(full_name)))

    with psycopg.connect(**server) as cursor:
        drop(cursor)
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(full_name)))
        if owner:
            cursor.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(owner)))
            cursor.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB PASSWORD 'x'").format(
                sql.Identifier(owner)))
            cursor.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
                sql.Identifier(full_name), sql.Identifier(owner)))
            values = {**values, "USER": owner, "PASSWORD": "x"}
    connections.databases[name] = {**values, "NAME": full_name}
    # Django refuses to open a database that the test did not ask for.
    connections[name].connect()
    try:
        if content:
            database.load(content, name)
        yield name
    finally:
        connections[name].close()
        del connections[name]
        del connections.databases[name]
        with psycopg.connect(**server) as cursor:
            drop(cursor)
            if owner:
                cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(owner)))


@pytest.fixture(scope="module")
def empty_site(django_db_setup, django_db_blocker, tmp_path_factory):
    """The dump of a site that has just been migrated."""
    path = tmp_path_factory.mktemp("dump") / "database.dump"
    with django_db_blocker.unblock():
        database.dump(path)
    return path


@pytest.fixture()
def old(empty_site, site):  # noqa: F811
    """The site to copy: two members, a session and a job in the queue."""
    with another_database("old", empty_site) as name:
        for number in (1, 2):
            ClubUser(
                username=f"rider{number}", email=f"rider{number}@example.com",
                first_name="Zoë", last_name="O'Neil; DROP TABLE x",
            ).save(using=name)
        with connections[name].cursor() as cursor:
            cursor.execute(
                "INSERT INTO django_session VALUES ('open-session', 'data', now() + interval '1 day')"
            )
            cursor.execute(
                "INSERT INTO django_q_ormq (key, payload, lock) VALUES ('clubcms', 'job', now())"
            )
        yield name


@pytest.fixture()
def new():
    """The database of a new server: there is nothing in it."""
    with another_database("new") as name:
        yield name


def names(using):
    return sorted(ClubUser.objects.using(using).values_list("username", flat=True))


def rows(using):
    """{table: every row as text}, for all the tables that a copy has."""
    found = {}
    with connections[using].cursor() as cursor:
        for table in connections[using].introspection.table_names(cursor):
            if table not in database.tables_left_empty():
                cursor.execute(f'SELECT t::text FROM "{table}" t ORDER BY 1')
                found[table] = [row[0] for row in cursor.fetchall()]
    return found


def count(using, table):
    with connections[using].cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {table}")
        return cursor.fetchone()[0]


def on_disk(site):  # noqa: F811
    return {
        path.relative_to(site).as_posix(): path.read_bytes()
        for path in sorted(site.rglob("*"))
        if path.is_file() and "/backups/" not in path.as_posix()
    }


def another_server(settings, tmp_path):
    """The same code on a machine that has no files."""
    settings.MEDIA_ROOT = tmp_path / "server2/media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "server2/private"
    return tmp_path / "server2"


def problem_of(call, *args, **options):
    with pytest.raises(BackupError) as error:
        call(*args, **options)
    return error.value.problem


# ── The round trip ─────────────────────────────────────────────────────────


def test_a_site_moves_to_a_new_server(old, new, store, settings, tmp_path):  # noqa: F811
    copy_id = engine.make_copy(store, using=old).manifest.copy_id
    before = rows(old)
    server = another_server(settings, tmp_path)

    plan = restore.prepare(store, copy_id)
    assert (len(plan.new), len(plan.changed), plan.same) == (len(FILES), 0, 0)
    assert not server.exists() and database.table_count(new) == 0
    restore.apply(store, plan, using=new)

    assert names(new) == ["rider1", "rider2"]
    assert rows(new) == before
    assert len(before) > 100 and sum(map(len, before.values())) > 100
    assert on_disk(server) == FILES
    # The next row gets a new number, not one that is taken.
    ClubUser(username="rider3", email="rider3@example.com").save(using=new)
    assert len(names(new)) == 3


def test_a_restore_needs_no_special_right_on_the_server(old, empty_site, local):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    before = rows(old)

    # The user of the site owns its database and nothing else.
    with another_database("mine", empty_site, owner=f"{connection.settings_dict['NAME']}_owner") as mine:
        with connections[mine].cursor() as cursor:
            cursor.execute("SELECT rolsuper OR rolcreatedb FROM pg_roles WHERE rolname = current_user")
            assert cursor.fetchone() == (False,)
        plan = restore.prepare(local, copy_id)
        restore.apply(local, plan, using=mine)
        restore.apply(local, plan, using=mine)
        assert rows(mine) == before
        restore.finish(using=mine)
        assert engine.make_copy(local, using=mine).manifest.database_size > 0


def test_what_must_not_come_back_is_left_out(old, new, local):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id

    restore.apply(local, restore.prepare(local, copy_id), using=new)

    assert count(old, "django_session") == count(old, "django_q_ormq") == 1
    for table in database.tables_left_empty():
        assert count(new, table) == 0


def test_the_restored_files_have_the_right_permissions(old, new, local, settings, tmp_path):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    server = another_server(settings, tmp_path)

    restore.apply(local, restore.prepare(local, copy_id), using=new)

    def mode(path):
        return stat.S_IMODE((server / path).stat().st_mode)

    assert mode("media/documents/statute.pdf") == 0o644
    assert mode("media/documents") == 0o755
    assert mode("private/photo_uploads/w\u00e0iting.jpg") == 0o600
    assert mode("private/photo_uploads") == 0o700


# ── Over a site that is already there ──────────────────────────────────────


def test_a_restore_replaces_what_is_there(old, local, site):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    ClubUser.objects.using(old).filter(username="rider1").delete()
    ClubUser(username="later", email="later@example.com").save(using=old)
    with connections[old].cursor() as cursor:
        # From a newer version of the code: ``migrate`` would find them already there.
        cursor.execute("CREATE TABLE newer_table (id serial PRIMARY KEY, name text)")
        cursor.execute("CREATE VIEW newer_view AS SELECT name FROM newer_table")
        cursor.execute("CREATE FUNCTION newer(t newer_table) RETURNS int LANGUAGE sql AS 'SELECT 1'")
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    (site / "media/original_images/ride.jpg").unlink()
    (site / "media/later.jpg").write_bytes(b"later")

    plan = restore.prepare(local, copy_id)
    assert [file.path for file in plan.new] == ["original_images/ride.jpg"]
    assert [file.path for file in plan.changed] == ["documents/statute.pdf"]
    assert (plan.same, plan.extra) == (3, 1)
    restore.apply(local, plan, using=old)

    assert names(old) == ["rider1", "rider2"]
    with connections[old].cursor() as cursor:
        tables = connections[old].introspection.table_names(cursor, include_views=True)
    assert not {"newer_table", "newer_view"} & set(tables)
    # A file that the copy does not have stays.
    assert on_disk(site) == {**FILES, "media/later.jpg": b"later"}


@pytest.fixture()
def another_disk(site):  # noqa: F811
    """The documents are on another file system, and a link brings there."""
    disk = Path(tempfile.mkdtemp(dir="/dev/shm")) if os.path.isdir("/dev/shm") else site
    if disk.stat().st_dev == site.stat().st_dev:
        pytest.skip("this computer has no other file system to write on")
    shutil.move(site / "media/documents", disk / "documents")
    (site / "media/documents").symlink_to(disk / "documents")
    yield disk
    shutil.rmtree(disk)


def test_the_files_of_a_linked_folder_come_back_too(old, local, site, another_disk):  # noqa: F811
    (site / "media/documents/2026/may").mkdir(parents=True)
    (site / "media/documents/2026/may/minutes.pdf").write_bytes(b"minutes")
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    before = on_disk(site / "media/documents/")
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    shutil.rmtree(site / "media/documents/2026")

    restore.apply(local, restore.prepare(local, copy_id), using=old)

    assert on_disk(site / "media/documents/") == before
    assert (site / "media/documents").is_symlink()
    assert (another_disk / "documents/statute.pdf").read_bytes() == b"statute"


def waiting(site):  # noqa: F811
    return [path.name for path in site.rglob(".*")]


def test_what_a_killed_restore_left_is_no_part_of_the_site(old, local, site):  # noqa: F811
    left = site / f"media/documents/{files.waiting_name('20260101T000000Z-abcdef', 7)}"
    left.write_bytes(b"half")

    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    plan = restore.prepare(local, copy_id)
    assert (plan.same, plan.extra) == (len(FILES), 0)
    restore.apply(local, plan, using=old)

    assert on_disk(site) == FILES


def test_a_restore_that_fails_changes_nothing(old, local, site, monkeypatch):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    ClubUser(username="later", email="later@example.com").save(using=old)
    (site / "media/documents/statute.pdf").write_bytes(b"changed")
    before, files = rows(old), on_disk(site)
    plan = restore.prepare(local, copy_id)

    # The last command of the script fails, when all the tables are already the new ones.
    programs = site / "bin"
    programs.mkdir()
    real = shutil.which("pg_restore")
    for name, script in {
        "error at the end": f'{real} "$@"; echo "SELECT 1/0;"',
        "stops in the middle": f'{real} "$@" | head -c 200000; exit 1',
    }.items():
        (programs / "pg_restore").write_text(
            f'#!/bin/sh\ncase "$*" in *--list*) exec {real} "$@";; esac\n{script}\n'
        )
        (programs / "pg_restore").chmod(0o755)
        with monkeypatch.context() as patch:
            patch.setenv("PATH", f"{programs}:/usr/local/bin:/usr/bin:/bin")
            assert problem_of(restore.apply, local, plan, using=old) == Problem.OTHER, name
        assert rows(old) == before, name
    shutil.rmtree(programs)
    assert on_disk(site) == files
    # It is still the same site, so its copies go on.
    assert not installation.is_paused()


def test_the_pause_begins_before_the_database_changes(old, local, site, monkeypatch):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    ClubUser(username="later", email="later@example.com").save(using=old)
    plan = restore.prepare(local, copy_id)
    before = rows(old)

    def full(safety):
        raise BackupError(Problem.DISK)

    with monkeypatch.context() as patch:
        patch.setattr(installation, "pause", full)
        assert problem_of(restore.apply, local, plan, using=old) == Problem.DISK
    assert rows(old) == before

    # The database has changed, but its last answer is lost.
    programs = site / "bin"
    programs.mkdir()
    (programs / "psql").write_text(f'#!/bin/sh\n{shutil.which("psql")} "$@"\nexit 1\n')
    (programs / "psql").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/usr/local/bin:/usr/bin:/bin")
    assert problem_of(restore.apply, local, plan, using=old) == Problem.OTHER
    assert names(old) == ["rider1", "rider2"]
    assert installation.is_paused()


def test_a_folder_that_was_made_for_nothing_goes_away(old, new, local, settings, tmp_path, monkeypatch):  # noqa: F811
    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    server = another_server(settings, tmp_path)
    (server / "media").mkdir(parents=True)
    plan = restore.prepare(local, copy_id)

    def fail(*args, **options):
        assert (server / "media/original_images").is_dir()
        raise BackupError(Problem.OTHER)

    monkeypatch.setattr(database, "load", fail)
    assert problem_of(restore.apply, local, plan, using=new) == Problem.OTHER

    left = [path.name for path in server.rglob("*") if "backups" not in path.parts]
    assert sorted(left) == ["media", "private"]  # the copies of this server are in the second


# ── The locks of the one transaction ───────────────────────────────────────


def test_the_locks_of_a_restore_are_counted_well(old, site):  # noqa: F811
    """PostgreSQL says how many the transaction has just before its end."""
    dump = site / "dump"
    database.dump(dump, old)
    guess = database.locks_needed(dump, old)
    command, env = database._command("psql", old)
    script = subprocess.run(
        ["pg_restore", "--no-owner", "--no-privileges", "--file=-", str(dump)],
        capture_output=True, check=True,
    ).stdout
    count = b"\nSELECT 'locks ' || count(*) FROM pg_locks WHERE pid = pg_backend_pid();\nROLLBACK;\n"

    done = subprocess.run(
        [*command, "--no-psqlrc", "--quiet", "--tuples-only", "--set=ON_ERROR_STOP=1"],
        input=f"BEGIN;\n{database.EMPTY_THE_DATABASE}\n".encode() + script + count,
        env=env, capture_output=True, check=True,
    )

    (real,) = [int(line.split()[1]) for line in done.stdout.decode().splitlines() if " locks " in line]
    assert real <= guess < real * 1.2


def test_a_server_with_too_few_locks_is_told_at_once(old, local, site, monkeypatch):  # noqa: F811
    """
    The test plays the error. With a real one, every other session of the server that needs
    a lock at that moment fails too, and the server can be shared with other work.
    """
    taken = []

    def no_room(execute, query, params, many, context):
        result = execute(query, params, many, context)
        if "pg_advisory_xact_lock_shared" in query:
            taken.append(advisory_locks())
            raise OperationalError("out of shared memory") from psycopg.errors.OutOfMemory()
        return result

    def advisory_locks():
        with connections[old].cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
            )
            return cursor.fetchone()[0]

    copy_id = engine.make_copy(local, using=old).manifest.copy_id
    (site / "media/documents/statute.pdf").unlink()
    plan = restore.prepare(local, copy_id)
    before = rows(old)
    monkeypatch.setattr(database, "locks_needed", lambda path, using: 3_000)
    monkeypatch.setattr(restore, "_fetch_files", lambda *args: pytest.fail("it has begun"))

    with (
        connections[old].execute_wrapper(no_room),
        pytest.raises(database.TooFewLocks, match=r"3000 locks.*max_locks_per_transaction = \d+"),
    ):
        restore.apply(local, plan, using=old)

    assert taken == [3_000]
    assert rows(old) == before
    assert advisory_locks() == 0


@pytest.mark.parametrize("part", ["database", "file"])
def test_a_damaged_copy_changes_nothing(old, store, site, service, part):  # noqa: F811
    copy_id = engine.make_copy(store, using=old).manifest.copy_id
    (site / "media/documents/statute.pdf").unlink()
    before, files = rows(old), on_disk(site)
    plan = restore.prepare(store, copy_id)
    (missing,) = plan.new
    name = store.database_name(copy_id) if part == "database" else store.file_name(missing.sha256)
    if store.destination.leaves_the_server:
        kept, key = service.files, f"club/{store.folder}{name}"
        kept[key] = kept[key][:-1]
    else:
        path = store.destination.folder / store.folder / name
        path.write_bytes(path.read_bytes()[:-1])

    assert problem_of(restore.apply, store, plan, using=old) == Problem.DAMAGED

    assert rows(old) == before
    assert on_disk(site) == files


def test_a_copy_of_a_newer_version_is_refused(old, local):  # noqa: F811
    made = engine.make_copy(local, using=old).manifest
    made.migrations.append(["core", "9999_from_the_future"])
    local.put_manifest(made)
    before = rows(old)

    plan = restore.prepare(local, made.copy_id)

    assert plan.unknown == [["core", "9999_from_the_future"]]
    assert problem_of(restore.apply, local, plan, using=old) == Problem.NEWER
    assert rows(old) == before


def test_another_recovery_key_finds_no_copy(old, cloud, service):  # noqa: F811
    copy_id = engine.make_copy(cloud, using=old).manifest.copy_id

    other = Store(s3_place(service), INSTALLATION, RECOVERY_KEY[::-1])

    assert other.copies() == []
    assert problem_of(restore.prepare, other, copy_id) == Problem.MISSING


@pytest.mark.parametrize("path", ["../outside", "/etc/outside", "a/../../outside", ""])
def test_a_list_cannot_write_outside_the_site(old, local, path):  # noqa: F811
    made = engine.make_copy(local, using=old).manifest
    name = local.manifest_name(made.copy_id)
    content = made.to_bytes().replace(b'"documents/statute.pdf"', f'"{path}"'.encode())
    assert content != made.to_bytes()
    local.put(name, [content], len(content))

    assert problem_of(restore.prepare, local, made.copy_id) == Problem.DAMAGED


def test_a_copy_taken_from_the_cloud_with_another_program(old, cloud, service, tmp_path):  # noqa: F811
    """The bucket downloaded to a folder is a store like the others."""
    from apps.core.backups.destinations.local import LocalFolder

    copy_id = engine.make_copy(cloud, using=old).manifest.copy_id
    for name, content in service.files.items():
        path = tmp_path / "download" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    downloaded = Store(LocalFolder(tmp_path / "download/club"), INSTALLATION, RECOVERY_KEY)

    assert engine.check_copy(downloaded, copy_id) == set()
