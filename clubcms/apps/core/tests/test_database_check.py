"""The check that entrypoint.sh repeats while it waits for the database."""

import os
import subprocess
import sys
from urllib.parse import quote

import psycopg
import pytest
from django.conf import settings
from django.db import connection

from clubcms.database_check import find_problem

# A piece of the password in each address below.
SECRET = "S3CRET"


# The answers of the command: another try may go better, or not.
TRY_AGAIN, WRONG_SETTING = 1, 2


def _check(url, **variables):
    """The command of entrypoint.sh, with this address."""
    return subprocess.run(
        [sys.executable, "-m", "clubcms.database_check"],
        cwd=settings.BASE_DIR,
        env=os.environ | {"DATABASE_URL": url} | variables,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    ("url", "answer", "reason"),
    [
        (f"postgis://club:{SECRET}@127.0.0.1:1/clubdb", WRONG_SETTING, "must start with"),
        (f"club:{SECRET}@127.0.0.1/clubdb", WRONG_SETTING, "must start with"),
        (f"postgres://club:{SECRET}%zz%@127.0.0.1:1/clubdb", TRY_AGAIN, "nothing answers"),
        (f"postgres://club:{SECRET}@127.0.0.1:1/clubdb", TRY_AGAIN, "nothing answers"),
        (f"postgres://club:a/{SECRET}@b%{SECRET}@127.0.0.1:1/clubdb", TRY_AGAIN, "nothing answers"),
        (f"postgres://club:{SECRET}@127.0.0.1:{SECRET}/clubdb", WRONG_SETTING, "port"),
        (f"postgres://club:{SECRET}@127.0.0.1:99999/clubdb", WRONG_SETTING, "port"),
        # Without "@" the password is read as the port.
        (f"postgres://club:{SECRET}/clubdb", WRONG_SETTING, "port"),
        ("", WRONG_SETTING, "empty"),
    ],
)
def test_the_log_gets_the_reason_and_never_the_address(url, answer, reason):
    result = _check(url)

    output = result.stdout + result.stderr
    assert result.returncode == answer
    assert reason in output
    assert output.count("\n") == 1  # no traceback
    for part in (SECRET, "club:", "clubdb", "127.0.0.1", "99999"):
        assert part not in output


@pytest.mark.parametrize("name", ["DEMO_RESET_MINUTES", "NOTIFICATION_MAX_AGE_HOURS"])
def test_another_wrong_setting_is_named_without_its_value(name):
    # The password can end up in the wrong line of .env
    result = _check(f"postgres://club:{SECRET}@127.0.0.1:1/clubdb", **{name: SECRET})

    output = result.stdout + result.stderr
    assert result.returncode == WRONG_SETTING
    assert name in output
    assert output.count("\n") == 1
    for part in (SECRET, "club:", "clubdb", "127.0.0.1"):
        assert part not in output


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ('FATAL:  password authentication failed for user "S3CRET"', "user or the password"),
        ('FATAL:  database "S3CRET" does not exist', "no database or no user"),
        ("failed to resolve host 'S3CRET': [Errno -2] Name or service not known", "host"),
        ("FATAL:  the database system is starting up", "starting"),
        ("connection timeout expired", "nothing answers"),
        ("something new about S3CRET", "log of the database"),
    ],
)
def test_the_words_of_the_driver_stay_out(monkeypatch, message, reason):
    def refuse(**kwargs):
        raise psycopg.OperationalError(message)

    monkeypatch.setattr(psycopg, "connect", refuse)
    problem = find_problem("postgres://club:x@db/clubdb")

    assert reason in problem
    assert SECRET not in problem


def test_an_error_that_is_not_of_the_database_is_not_shown_either(monkeypatch):
    def refuse(**kwargs):
        raise ValueError(SECRET)

    monkeypatch.setattr(psycopg, "connect", refuse)
    problem = find_problem("postgres://club:x@db/clubdb")

    assert "ValueError" in problem
    assert SECRET not in problem


def test_the_address_is_read_as_django_reads_it(monkeypatch):
    calls = []

    class Connection:
        def close(self):
            calls.append("closed")

    def connect(**kwargs):
        calls.append(kwargs)
        return Connection()

    monkeypatch.setattr(psycopg, "connect", connect)

    assert find_problem("postgres://club:p/a@s%s%40@db:6432/clubdb") == ""
    assert calls == [
        {
            "host": "db",
            "port": "6432",
            "dbname": "clubdb",
            "user": "club",
            "password": "p/a@s%s@",
            "connect_timeout": 5,
        },
        "closed",
    ]


def test_the_database_of_the_site_passes_the_check(db):
    if connection.vendor != "postgresql":
        pytest.skip("this run has no PostgreSQL")
    values = connection.settings_dict
    user, password, name = (quote(values[key], safe="") for key in ("USER", "PASSWORD", "NAME"))
    url = f"postgres://{user}:{password}@{values['HOST']}:{values['PORT']}/{name}"

    result = _check(url)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
