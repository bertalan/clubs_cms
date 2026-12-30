"""The name that keeps the copies of two servers apart, and the pause after a restore."""

import shutil
import stat

import pytest
from django.db import ProgrammingError, connection

from apps.core.backups import cleaning, installation
from apps.core.backups.store import Store, backups_folder, folder_name
from apps.core.tests.backup_fixtures import local, site  # noqa: F401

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


@pytest.mark.parametrize("what", ["address", "database"])
def test_a_server_cloned_with_its_files_is_another_installation(settings, tmp_path, monkeypatch, what):
    settings.WAGTAILADMIN_BASE_URL = "https://www.example.com"
    name = installation.name()
    shutil.copytree(settings.PRIVATE_MEDIA_ROOT, tmp_path / "server2")
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "server2"
    assert installation.name() == name

    if what == "address":
        settings.WAGTAILADMIN_BASE_URL = "https://test.example.com"
    else:
        monkeypatch.setattr(installation, "_database_server", lambda: "1")

    assert installation.name() != name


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
