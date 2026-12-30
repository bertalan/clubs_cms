"""The database in and out of a copy, with the programs of PostgreSQL."""

import logging
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import suppress

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connections
from django.db.migrations.loader import MigrationLoader
from django_q.models import OrmQ

from apps.core.backups.deadline import Deadline
from apps.core.backups.problems import BackupError, Problem

logger = logging.getLogger(__name__)

PROGRAMS = ("pg_dump", "pg_restore", "psql")

# Before the tables of the copy come in, in the same transaction. A table that is newer
# than the copy goes away too, or a later ``migrate`` would find it already there. What an
# extension owns stays.
EMPTY_THE_DATABASE = """
SET lock_timeout = '30s';
SET client_min_messages = warning;
DO $$
DECLARE
    -- Complete before the first one goes: a CASCADE can take away the next ones.
    commands text[] := ARRAY(
        SELECT format('DROP %s IF EXISTS public.%I CASCADE', CASE c.relkind
            WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW'
            WHEN 'f' THEN 'FOREIGN TABLE' WHEN 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, c.relname)
        FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p','v','m','f','S')
        AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')
        ORDER BY c.relkind = 'S'
    ) || ARRAY(
        SELECT format('DROP ROUTINE IF EXISTS %s CASCADE', p.oid::regprocedure)
        FROM pg_proc p
        WHERE p.pronamespace = 'public'::regnamespace
        AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
    );
    command text;
BEGIN
    FOREACH command IN ARRAY commands LOOP
        EXECUTE command;
    END LOOP;
END $$;
"""


def missing_programs():
    return [name for name in PROGRAMS if not shutil.which(name)]


def _command(program, using):
    """The program with the address of the database. The password is not in the arguments."""
    database = connections[using].settings_dict
    command = [
        program,
        "--no-password",
        f"--host={database['HOST']}",
        f"--port={database['PORT']}",
        f"--username={database['USER']}",
        f"--dbname={database['NAME']}",
    ]
    return command, {**os.environ, "PGPASSWORD": database["PASSWORD"]}


def tables_left_empty():
    """
    Their rows are not in the copy. A job in the queue would run again after a restore, and
    a session that was closed would be open again. The cache fills by itself.
    """
    caches = [
        cache["LOCATION"]
        for cache in settings.CACHES.values()
        if cache["BACKEND"].endswith("DatabaseCache")
    ]
    return [OrmQ._meta.db_table, Session._meta.db_table, *caches]


def size_guess(using="default"):
    """Bytes that the copy needs at most. It is compressed and has no indexes."""
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0] // 2


def dump(path, using="default", deadline=None):
    """Write a compressed copy in a new file that only the site reads, and check it."""
    command, env = _command("pg_dump", using)
    command += ["--format=custom", *(f"--exclude-table-data={t}" for t in tables_left_empty())]
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(descriptor, "wb") as file:
        _run(command, Problem.DUMP, deadline, env=env, stdout=file)
    check(path, Problem.DUMP)


def check(path, problem=Problem.DAMAGED):
    """Raise ``BackupError`` unless ``pg_restore`` can read the list of what is inside."""
    result = _run(["pg_restore", "--list", str(path)], problem, stdout=subprocess.PIPE)
    if b"TABLE DATA public django_migrations" not in result.stdout:
        raise BackupError(problem, "no tables")


def _run(command, problem, deadline=None, **options):
    try:
        with tempfile.TemporaryFile() as errors:
            result = subprocess.run(
                command, stderr=errors, timeout=(deadline or Deadline()).left, **options
            )
            errors.seek(0)
            text = errors.read(2000).decode(errors="replace")
    except subprocess.TimeoutExpired:
        raise BackupError(Problem.SLOW, command[0]) from None
    except OSError as error:
        # The program is not installed.
        raise BackupError(problem, f"{command[0]}: {type(error).__name__}") from error
    if result.returncode != 0:
        full = "No space left on device" in text
        logger.error("%s: %s", command[0], text)
        raise BackupError(Problem.DISK if full else problem, command[0])
    return result


# ── The way back ───────────────────────────────────────────────────────────


def load(path, using="default"):
    """
    Put the copy in place of everything that is in the database.

    One transaction: if anything goes wrong the database is as it was. So the end is
    written only after ``pg_restore`` has finished well, never by ``psql`` on its own.
    """
    command, env = _command("psql", using)
    command += ["--no-psqlrc", "--quiet", "--set=ON_ERROR_STOP=1", "--output=/dev/null"]
    script = ["pg_restore", "--no-owner", "--no-privileges", "--file=-", str(path)]
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors
        ) as psql,
        subprocess.Popen(script, stdout=subprocess.PIPE, stderr=errors) as reader,
    ):
        complete = False
        try:
            psql.stdin.write(f"BEGIN;\n{EMPTY_THE_DATABASE}\n".encode())
            shutil.copyfileobj(reader.stdout, psql.stdin)
            if reader.wait() == 0:
                psql.stdin.write(b"\nCOMMIT;\n")
                complete = True
            psql.stdin.close()
        except BrokenPipeError:  # psql has stopped at an error
            complete = False
            reader.kill()
            with suppress(BrokenPipeError):
                psql.stdin.close()
        worked = psql.wait() == 0 and complete
        errors.seek(0)
        text = errors.read(20000).decode(errors="replace")
    if not worked:
        # Only the errors: the lines around them can quote a row of the site.
        lines = re.findall(r"(?:ERROR|FATAL|error): .*", text)
        raise BackupError(Problem.OTHER, "; ".join(lines[:3]) or "psql")


def others_connected(using="default"):
    """How many other programs use the database: the site or the worker is still running."""
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
            " AND pid <> pg_backend_pid() AND backend_type = 'client backend'"
        )
        return cursor.fetchone()[0]


def table_count(using="default"):
    connection = connections[using]
    with connection.cursor() as cursor:
        return len(connection.introspection.table_names(cursor))


# ── The version of the code ────────────────────────────────────────────────


def applied_migrations(using="default"):
    """The state of the database, only for the apps that the code has now."""
    loader = MigrationLoader(connections[using])
    known = _known(loader)
    return sorted(key for key in loader.applied_migrations if key in known)


def unknown_migrations(migrations):
    """Those that this version of the code does not have: a newer one made the copy."""
    known = _known(MigrationLoader(None))
    return [key for key in migrations if tuple(key) not in known]


def _known(loader):
    known = set(loader.disk_migrations)
    for migration in loader.disk_migrations.values():
        known.update(migration.replaces)
    return known
