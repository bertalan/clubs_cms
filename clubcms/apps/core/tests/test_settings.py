"""Settings that are read from the environment."""

import json
import os
import subprocess
import sys

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from clubcms.settings.base import database_from_url


def _postgres(**changes):
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "clubdb",
        "USER": "club",
        "PASSWORD": "secret",
        "HOST": "db",
        "PORT": "5432",
    } | changes


@pytest.mark.parametrize(
    ("url", "changes"),
    [
        ("postgres://club:secret@db:5432/clubdb", {}),
        ("postgresql://club:secret@db:5432/clubdb", {}),
        ("postgresql://club:secret@10.0.0.5:6432/clubdb", {"HOST": "10.0.0.5", "PORT": "6432"}),
        ("postgres://club:secret@db/clubdb", {}),
        ("postgres://club:p%40ss%3A%2F%25@db/clubdb", {"PASSWORD": "p@ss:/%"}),
        ("postgres://my%20club:secret@db/clubdb", {"USER": "my club"}),
        # Written without encoding, as older .env files may do.
        ("postgres://club:p#s?s%@db/clubdb", {"PASSWORD": "p#s?s%"}),
        ("postgres://club:p@s:s/@db/clubdb", {"PASSWORD": "p@s:s/"}),
    ],
)
def test_a_postgresql_address(url, changes):
    assert database_from_url(url) == _postgres(**changes)


def test_without_an_address_the_database_is_a_local_file():
    assert database_from_url("")["ENGINE"] == "django.db.backends.sqlite3"


@pytest.mark.parametrize(
    "url", ["mysql://club:secret@db/clubdb", "postgres:club:secret@db", "club:secret@db/clubdb"]
)
def test_an_unknown_address_stops_the_site_without_showing_the_password(url):
    with pytest.raises(ImproperlyConfigured, match="postgresql://") as error:
        database_from_url(url)

    assert "secret" not in str(error.value)


def _prod(name, **env):
    """The value of a production setting in a new process with these variables."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import json; from clubcms.settings import prod; print(json.dumps(prod.{name}))",
        ],
        cwd=settings.BASE_DIR,
        env={"PATH": os.environ["PATH"], "SECRET_KEY": "test-only"} | env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("env", "sender"),
    [
        ({"DEFAULT_FROM_EMAIL": "Club <info@club.org>"}, "Club <info@club.org>"),
        ({"ALLOWED_HOSTS": "club.org,www.club.org"}, "noreply@club.org"),
        ({"ALLOWED_HOSTS": "*,.club.org", "DEFAULT_FROM_EMAIL": ""}, "noreply@club.org"),
        ({}, "noreply@localhost"),
    ],
    ids=["from-env", "first-domain", "wildcards", "nothing-set"],
)
def test_the_sender_belongs_to_the_site(env, sender):
    assert _prod("DEFAULT_FROM_EMAIL", **env) == sender


@pytest.mark.parametrize(
    ("env", "language"),
    [
        ({"MEMBER_EMAIL_LANGUAGE": "it"}, "it"),
        ({"MEMBER_EMAIL_LANGUAGE": ""}, "en"),
        ({}, "en"),
    ],
    ids=["from-env", "empty", "nothing-set"],
)
def test_the_language_of_the_member_emails(env, language):
    assert _prod("MEMBER_EMAIL_LANGUAGE", **env) == language


@pytest.mark.parametrize(
    ("name", "on_a_demo"),
    [
        ("EMAIL_BACKEND", "apps.core.mail.DemoSiteBackend"),
        ("FILE_UPLOAD_HANDLERS", ["apps.core.demo.uploads.DemoUploadHandler"]),
    ],
)
def test_only_a_demo_site_stops_the_emails_and_the_large_files(name, on_a_demo):
    assert _prod(name, DEMO_SITE="True") == on_a_demo
    with pytest.raises((AssertionError, subprocess.CalledProcessError)):
        assert _prod(name) == on_a_demo


def test_a_mail_server_that_does_not_answer_stops_no_page():
    """Gunicorn kills a request after 30 seconds."""
    assert 0 < _prod("EMAIL_TIMEOUT") < 30
