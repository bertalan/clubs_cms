"""
Work that only one process at a time may do, in the worker or from the command line.

The locks are advisory locks of PostgreSQL, which gives them back also when the process is
killed. Each one is a number that nothing else in the database uses.
"""

from contextlib import contextmanager

from django.db import DatabaseError, connection, transaction

RELOAD_START = 7204101
RELOAD_RUN = 7204102
BACKUP_START = 7204103
BACKUP_RUN = 7204104
ADDRESS_TURN = 7204105
DEMO_UPLOAD = 7204106


def is_locked(lock):
    """Whether another process holds the lock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            " AND classid = 0 AND objid = %s AND granted AND pid <> pg_backend_pid())",
            [lock],
        )
        return cursor.fetchone()[0]


@contextmanager
def one_at_a_time(lock):
    """A transaction for a short piece of work: the others wait for its end."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock])
        yield


@contextmanager
def if_free(lock):
    """Whether this process may do a long work: False while another one does it."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [lock])
        mine = cursor.fetchone()[0]
    try:
        yield mine
    finally:
        if mine:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [lock])
            except DatabaseError:
                connection.close()
