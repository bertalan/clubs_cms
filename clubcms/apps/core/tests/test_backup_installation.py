"""The name that keeps the copies of two servers apart, and the pause after a restore."""

import hashlib
import shutil
import stat
from urllib.parse import urlsplit

import pytest
from django.conf import settings as django_settings
from django.db import ProgrammingError, connection, connections

from apps.core.backups import cleaning, installation
from apps.core.backups.store import Store, backups_folder, folder_name
from apps.core.backups.problems import BackupError, Problem
from apps.core.tests.backup_fixtures import local, out_of_reach, site  # noqa: F401
from apps.core.tests.test_backup_restore import another_database

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("site")]


def test_the_name_is_always_the_same():
    name = installation.name()

    assert installation.name() == name
    assert folder_name(name, "0123456789ab") == f"0123456789ab/{name}/"
    assert stat.S_IMODE((backups_folder() / "installation").stat().st_mode) == 0o600


def test_another_folder_of_the_copies_is_another_installation(settings, tmp_path):
    name = installation.name()

    settings.PRIVATE_MEDIA_ROOT = tmp_path / "server2/private"

    assert installation.name() != name


def test_a_test_in_another_database_of_the_same_server_is_another_installation(
    settings, tmp_path, monkeypatch
):
    """Made with ``createdb --template`` and ``cp -a``, and the address is still the real one."""
    name = installation.name()
    shutil.copytree(settings.PRIVATE_MEDIA_ROOT, tmp_path / "test")
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "test"

    with another_database("test_site") as alias:
        monkeypatch.setattr(installation, "connection", connections[alias])

        assert installation.name() != name


@pytest.mark.parametrize("what", ["address", "database", "host of the database"])
def test_a_server_cloned_with_its_files_is_another_installation(settings, tmp_path, monkeypatch, what):
    settings.WAGTAILADMIN_BASE_URL = "https://www.example.com"
    name = installation.name()
    shutil.copytree(settings.PRIVATE_MEDIA_ROOT, tmp_path / "server2")
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "server2"
    assert installation.name() == name

    if what == "address":
        settings.WAGTAILADMIN_BASE_URL = "https://test.example.com"
    elif what == "host of the database":
        # A snapshot of a managed database has the same number inside.
        monkeypatch.setitem(connection.settings_dict, "HOST", "db2.example.com")
    else:
        monkeypatch.setattr(installation, "_database_server", lambda: "1")

    assert installation.name() != name


@pytest.fixture()
def host(monkeypatch):
    """Change what the settings call the server of the database."""
    return lambda name: monkeypatch.setitem(connection.settings_dict, "HOST", name)


def name_of_the_first_release():
    """How the site made its name when every host counted as it was written."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT system_identifier, current_database() FROM pg_control_system()")
        server, database = cursor.fetchone()
    values = connection.settings_dict
    parts = [
        (backups_folder() / "installation").read_text(), str(server), values["HOST"],
        str(values["PORT"]), database, urlsplit(django_settings.WAGTAILADMIN_BASE_URL).netloc,
    ]
    return f"site-{hashlib.sha256(chr(10).join(parts).encode()).hexdigest()[:12]}"


@pytest.mark.parametrize("first", installation.THIS_SERVER)
def test_every_name_of_this_server_is_the_same_installation(host, first):
    host(first)
    name = installation.name()

    for other in installation.THIS_SERVER:
        host(other)
        assert installation.name() == name


def test_the_name_changes_with_the_rest_also_on_this_server(host, settings):
    host("localhost")
    name = installation.name()

    settings.WAGTAILADMIN_BASE_URL = "https://test.example.com"
    assert installation.name() != name
    settings.WAGTAILADMIN_BASE_URL = "https://test2.example.com"
    assert installation.name() != name
    host("db.example.com")
    assert installation.name() != name


@pytest.mark.parametrize("place", ["site", "before-restore"])
@pytest.mark.parametrize("before", installation.THIS_SERVER)
@pytest.mark.parametrize("now", installation.THIS_SERVER)
def test_the_copies_already_made_are_still_of_this_installation(host, before, now, place):
    """From a version that gave another name to each host. The host can change with the update."""
    installation.name()  # makes the number
    host(before)
    name = name_of_the_first_release()
    (backups_folder() / place / name).mkdir(parents=True)

    host(now)

    assert installation.name() == name


def test_with_copies_under_two_names_the_one_in_use_stays(host):
    installation.name()
    for before in installation.THIS_SERVER:
        host(before)
        (backups_folder() / "site" / name_of_the_first_release()).mkdir(parents=True)
    host("127.0.0.1")
    in_use = name_of_the_first_release()

    assert installation.name() == in_use
    host("localhost")
    assert installation.name() == in_use


def test_the_name_with_a_server_elsewhere_is_the_one_of_the_first_release(host):
    host("db.example.com")
    name = installation.name()

    assert name == name_of_the_first_release()


def test_the_number_of_the_database_server_may_be_hidden(monkeypatch):
    assert installation._database_server().isdigit()

    with connection.execute_wrapper(refuse):
        assert installation._database_server() == ""
    # The transaction still works.
    assert installation._database_server().isdigit()


def refuse(execute, query, *args):
    if "pg_control_system" in query:
        raise ProgrammingError("permission denied")
    return execute(query, *args)


def test_a_number_that_was_half_written_is_replaced():
    backups_folder().joinpath("installation").write_text("123")

    assert installation.name() == installation.name()
    assert len(backups_folder().joinpath("installation").read_text()) == 32


@pytest.mark.parametrize("name", ["", "0123456789ab", "site-..", "site-0123456789ab/x"])
def test_nothing_is_written_or_deleted_without_an_installation(local, name):  # noqa: F811
    with pytest.raises(ValueError):
        Store(local.destination, name)
    with pytest.raises(ValueError):
        cleaning.delete_all(local.destination, name)


def test_the_pause_lasts_until_somebody_ends_it():
    assert not installation.is_paused()
    installation.end_pause()

    installation.pause()
    installation.pause()
    assert installation.is_paused()

    installation.end_pause()
    assert not installation.is_paused()


def test_the_pause_remembers_the_site_before_the_first_restore():
    first, second = "20261230T010000Z-00000a", "20261230T020000Z-00000b"
    assert installation.way_back() == ""

    installation.pause()  # a restore on an empty server has nothing to save
    assert installation.way_back() == ""
    installation.pause(first)
    installation.pause(second)
    installation.pause()
    assert installation.way_back() == first

    installation.end_pause()
    assert installation.way_back() == ""
    installation.pause(second)
    assert installation.way_back() == second


@pytest.mark.parametrize("out_of_reach", ["folder"], indirect=True)
def test_without_an_answer_the_copies_are_paused(out_of_reach):  # noqa: F811
    assert installation.is_paused() and installation.is_out_of_reach()

    out_of_reach()

    assert not installation.is_paused() and not installation.is_out_of_reach()


def test_a_folder_of_another_user_is_explained(out_of_reach):  # noqa: F811
    with pytest.raises(BackupError) as error:
        installation.name()

    assert error.value.problem == Problem.OWNER
