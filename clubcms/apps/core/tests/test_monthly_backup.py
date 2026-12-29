"""
deploy/clubs.betabi.it/monthly-backup.sh: one database copy per month, kept
for three months, apart from the copies that a deploy makes.
"""

import gzip
import os
import stat
import subprocess
from pathlib import Path

import pytest

BARE_METAL = Path(__file__).resolve().parents[3] / "deploy" / "clubs.betabi.it"
DUMP = """
echo "-- $PGPASSWORD"
echo 'CREATE TABLE t ();'
echo '-- PostgreSQL database dump complete'
"""


@pytest.fixture
def backup(tmp_path):
    folder = tmp_path / "backups" / "monthly"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    def stub(name, body):
        path = bin_dir / name
        path.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path / name}.calls"\n{body}\n')
        path.chmod(0o755)

    def run(month="2026-12", pg_dump=DUMP, url="postgres://club:secret@127.0.0.1:5432/clubdb"):
        stub("pg_dump", pg_dump)
        stub("date", f"echo {month}")
        return subprocess.run(
            ["bash", str(BARE_METAL / "monthly-backup.sh")],
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "BACKUP_DIR": str(folder),
                "DATABASE_URL": url,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    run.folder = folder
    run.names = lambda: sorted(path.name for path in folder.iterdir())
    run.pg_dump_calls = lambda: (tmp_path / "pg_dump.calls").read_text()
    return run


def test_the_copy_is_complete_and_private(backup):
    result = backup()

    assert result.returncode == 0, result.stderr
    assert backup.names() == ["monthly_2026-12.sql.gz"]
    copy = backup.folder / "monthly_2026-12.sql.gz"
    assert "CREATE TABLE" in gzip.decompress(copy.read_bytes()).decode()
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.folder.stat().st_mode) == 0o700


def test_the_password_is_not_on_the_command_line(backup):
    backup()

    assert "-- secret" in gzip.decompress(
        (backup.folder / "monthly_2026-12.sql.gz").read_bytes()
    ).decode()
    assert "secret" not in backup.pg_dump_calls()
    assert "clubdb" in backup.pg_dump_calls()


def test_an_encoded_password_is_decoded(backup):
    result = backup(url="postgresql://club:p%40ss%3A@127.0.0.1:5432/clubdb")

    assert result.returncode == 0, result.stderr
    copy = backup.folder / "monthly_2026-12.sql.gz"
    assert "-- p@ss:\n" in gzip.decompress(copy.read_bytes()).decode()


def test_three_months_are_kept(backup):
    for month in ["2026-11", "2026-12", "2027-01", "2027-02"]:
        assert backup(month).returncode == 0

    assert backup.names() == [
        "monthly_2026-12.sql.gz",
        "monthly_2027-01.sql.gz",
        "monthly_2027-02.sql.gz",
    ]


def test_other_files_are_never_deleted(backup):
    backup.folder.mkdir(parents=True)
    (backup.folder / "db_20261026_022936.sql.gz").touch()
    (backup.folder / "notes.txt").touch()

    for month in ["2026-11", "2026-12", "2027-01", "2027-02"]:
        backup(month)

    assert {"db_20261026_022936.sql.gz", "notes.txt"} <= set(backup.names())


@pytest.mark.parametrize(
    "pg_dump",
    ["echo 'CREATE TABLE t ();'; exit 1", "exit 0", "echo 'CREATE TABLE t ();'"],
    ids=["fails-halfway", "empty-dump", "truncated-dump"],
)
def test_a_failed_copy_deletes_nothing(backup, pg_dump):
    for month in ["2026-10", "2026-11", "2026-12"]:
        backup(month)
    before = {name: (backup.folder / name).read_bytes() for name in backup.names()}

    # Same month again, then a new month: the good copies stay as they are.
    for month in ["2026-12", "2027-01"]:
        result = backup(month, pg_dump=pg_dump)
        assert result.returncode != 0
        assert "ERROR" in result.stderr

    assert {name: (backup.folder / name).read_bytes() for name in backup.names()} == before


@pytest.mark.parametrize("url", ["", "sqlite:///db.sqlite3"])
def test_an_unusable_database_url_is_an_error(backup, url):
    result = backup(url=url)

    assert result.returncode != 0
    assert not backup.folder.exists()


def test_the_timer_runs_monthly_and_catches_up():
    timer = (BARE_METAL / "clubcms-backup.timer").read_text()
    service = (BARE_METAL / "clubcms-backup.service").read_text()

    assert "OnCalendar=*-*-01 " in timer
    assert "Persistent=true" in timer
    assert "User=clubcms" in service
    assert "UMask=0077" in service
