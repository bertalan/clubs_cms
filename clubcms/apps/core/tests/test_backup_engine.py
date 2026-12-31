"""How a copy is made, checked and, when it is old, deleted."""

import errno
import json
import os
import shutil
import socket
import stat
import time
from collections import namedtuple

import pytest

from apps.core.backups import (
    cleaning, database, engine, files, installation, jobs, places, recovery_key,
)
from apps.core.backups.deadline import Deadline
from apps.core.backups.destinations.local import LocalFolder
from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.store import Store, backups_folder
from apps.core.tests.backup_fixtures import (  # noqa: F401
    FILES, INSTALLATION, RECOVERY_KEY, cloud, local, quick_dump, s3_place, service, site, store,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("site", "quick_dump")]


def problem_of(call, *args, **options):
    with pytest.raises(BackupError) as error:
        call(*args, **options)
    return error.value.problem


def make(store):  # noqa: F811
    return engine.make_copy(store)


def content(store, copy_id):  # noqa: F811
    """What a restore would read."""
    return {
        f"{file.root}/{file.path}": b"".join(store.get(store.file_name(file.sha256)))
        for file in store.manifest(copy_id).files
    }


def work_folders():
    return [path.name for path in backups_folder().iterdir() if path.name.startswith("work-")]


# ── What a copy has inside ─────────────────────────────────────────────────


def test_a_copy_has_the_database_and_all_the_files(store):  # noqa: F811
    made = make(store)

    copy_id = made.manifest.copy_id
    assert store.copies() == [copy_id]
    assert content(store, copy_id) == FILES
    assert b"".join(store.get(store.database_name(copy_id))) == b"the database" * 1000
    assert engine.check_copy(store, copy_id) == set()
    assert made.sent == 12000 + sum(len(data) for data in set(FILES.values()))
    assert work_folders() == []


def test_the_list_says_what_made_the_copy(store):  # noqa: F811
    manifest = make(store).manifest

    assert manifest.size == 12000 + sum(len(data) for data in FILES.values())
    assert set(manifest.versions) == {
        "clubcms", "commit", "django", "wagtail", "python", "postgresql",
    }
    assert manifest.versions["postgresql"] == "16"
    assert ["core", "0001_transactional_models"] in manifest.migrations
    assert not database.unknown_migrations(manifest.migrations)
    assert database.unknown_migrations([["core", "9999_future"]]) == [["core", "9999_future"]]


def test_the_copies_of_the_server_are_not_in_a_copy(site, local):  # noqa: F811
    make(local)
    (site / "private" / "backups" / "site").mkdir()
    (site / "private" / "backups" / "site" / "x").write_bytes(b"x")
    waiting = files.waiting_name("20260101T000000Z-abcdef", 0)
    (site / "media/documents" / waiting).write_bytes(b"x")

    assert set(content(local, make(local).manifest.copy_id)) == set(FILES)


def test_the_same_file_is_kept_once_and_sent_once(store, site):  # noqa: F811
    first = make(store)
    assert len(store.sizes("files/")) == len(set(FILES.values()))
    (site / "media" / "new.jpg").write_bytes(b"new")

    second = make(store)

    assert second.sent == 12000 + 3
    assert len(second.sent_names) == 1
    assert len(store.copies()) == 2
    assert content(store, first.manifest.copy_id) == FILES
    assert content(store, second.manifest.copy_id) == {**FILES, "media/new.jpg": b"new"}


def test_a_link_to_another_disk_is_followed_and_a_loop_is_not(local, site, tmp_path):  # noqa: F811
    (tmp_path / "disk").mkdir()
    (tmp_path / "disk/far.jpg").write_bytes(b"far")
    (site / "media/disk").symlink_to(tmp_path / "disk")
    (site / "media/loop").symlink_to(site / "media")

    copy = content(local, make(local).manifest.copy_id)

    assert copy == {**FILES, "media/disk/far.jpg": b"far"}


# ── Outside the server ─────────────────────────────────────────────────────


def test_the_service_sees_no_name_and_no_content(cloud, service):  # noqa: F811
    make(cloud)

    outside = b"".join(name.encode() + data for name, data in service.files.items())
    for secret in (b"ride", b"statute", b"photo", b"the database", b"migrations", RECOVERY_KEY):
        assert secret not in outside
    # The checksum would tell who else has the same file.
    for file in cloud.manifest(cloud.copies()[0]).files:
        assert file.sha256.encode() not in outside


def test_nothing_leaves_the_server_without_a_key(service):  # noqa: F811
    assert problem_of(Store, s3_place(service), INSTALLATION) == Problem.KEYS


def test_another_key_does_not_see_the_copies(cloud, service):  # noqa: F811
    copy_id = make(cloud).manifest.copy_id
    other = Store(s3_place(service), INSTALLATION, RECOVERY_KEY[::-1])

    assert other.copies() == []
    other.folder = cloud.folder
    assert problem_of(other.manifest, copy_id) == Problem.DAMAGED


def test_on_the_server_only_the_site_reads_the_copies(local):  # noqa: F811
    make(local)

    modes = {
        (path.is_dir(), stat.S_IMODE(path.stat().st_mode))
        for path in local.destination.folder.rglob("*")
    }
    assert modes == {(True, 0o700), (False, 0o600)}


# ── What can go wrong ──────────────────────────────────────────────────────


def test_a_network_error_in_the_middle_makes_no_copy_and_the_next_goes_on(cloud, service):  # noqa: F811
    sent = []

    def fault(request):
        if request.command == "PUT" and "/files/" in request.path:
            sent.append(request.path)
            if len(sent) > 2:
                request.connection.shutdown(socket.SHUT_RDWR)
                request.close_connection = True
                return True
        return False

    service.faults.append(fault)
    assert problem_of(make, cloud) == Problem.UNREACHABLE
    assert cloud.copies() == []
    assert cloud.sizes("copies/") == {}
    assert work_folders() == []

    service.faults.clear()
    made = make(cloud)

    assert len(made.sent_names) == len(set(FILES.values())) - 2
    assert content(cloud, made.manifest.copy_id) == FILES


@pytest.mark.parametrize("part", ["database.dump", "manifest.json", "files/"])
def test_a_copy_that_comes_back_different_is_thrown_away(cloud, service, part):  # noqa: F811
    good = make(cloud).manifest.copy_id
    before = dict(service.files)

    class Forgetful(dict):
        """A service that says yes and saves something else."""

        def __setitem__(self, name, data):
            super().__setitem__(name, data[:-1] + bytes([data[-1] ^ 1]) if part in name else data)

    service.files = Forgetful(service.files)
    if part == "files/":
        (files.folder_of("media") / "new.jpg").write_bytes(b"new")

    assert problem_of(make, cloud) == Problem.DAMAGED
    assert cloud.copies() == [good]
    assert before.items() <= service.files.items()


MB, GB = 1024**2, 1024**3
usage = namedtuple("usage", "total used free")


@pytest.mark.parametrize(
    ("total", "free", "room"), [(20, 5, 3), (100, 10, 0), (100, 8, -2), (4000, 30, 20)]
)
def test_a_tenth_of_the_disk_is_not_for_the_copies(tmp_path, monkeypatch, total, free, room):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(total * GB, 0, free * GB))

    assert LocalFolder(tmp_path / "not/yet").room() == room * GB


@pytest.mark.parametrize("name", ["cloud", "local"])
def test_a_full_disk_stops_before_anything_is_written(request, monkeypatch, name):
    """A copy that leaves needs only the room of the database, one that stays much more."""
    place = request.getfixturevalue(name)
    free = {"cloud": 500 * MB, "local": 10 * GB}[name]
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(100 * GB, 0, free))

    assert problem_of(make, place) == Problem.DISK
    assert place.sizes() == {}
    assert work_folders() == []


def test_a_copy_that_leaves_the_server_needs_little_of_its_disk(cloud, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database, "size_guess", lambda using: 200 * MB)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(100 * GB, 0, 700 * MB))
    assert make(cloud).manifest.copy_id in cloud.copies()

    monkeypatch.setattr(database, "size_guess", lambda using: 201 * MB)
    assert problem_of(make, cloud) == Problem.DISK


def test_a_disk_that_fills_up_during_the_copy(local, monkeypatch):  # noqa: F811
    good = make(local).manifest.copy_id
    before = local.sizes()

    def full(descriptor):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)

    assert problem_of(make, local) == Problem.DISK
    assert local.copies() == [good]
    assert local.sizes() == before
    assert work_folders() == []


def test_a_disk_that_fills_up_later_gets_its_space_back(local, site, monkeypatch):  # noqa: F811
    good = make(local).manifest.copy_id
    before = local.sizes()
    for number in range(5):
        (site / f"media/new{number}.jpg").write_bytes(b"new" * number + b"photo")
    calls = []

    def full(descriptor, original=os.fsync):
        calls.append(original(descriptor))
        if len(calls) > 4:
            raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", full)
        assert problem_of(make, local) == Problem.DISK
    assert len(calls) == 5 and local.sizes() == before

    # A file that was damaged is good again: the earlier copy needs it.
    name = min(local.sizes("files/"), key=local.sizes().get)
    monkeypatch.setattr(engine, "wrong_sizes", full_at_the_end)
    assert problem_of(engine.make_copy, local, damaged={name}) == Problem.DISK
    assert local.sizes() == before
    assert content(local, good) == FILES


def full_at_the_end(store, manifest):  # noqa: F811
    raise BackupError(Problem.DISK)


def test_a_copy_that_takes_too_long_stops(cloud):  # noqa: F811
    assert problem_of(engine.make_copy, cloud, Deadline(-1)) == Problem.SLOW
    assert cloud.copies() == []
    assert work_folders() == []


def leave(path, hours=0):
    """What a run leaves when it is killed, so many hours ago."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"personal data")
    for changed in (path, path.parent):
        os.utime(changed, times=(time.time() - hours * 3600,) * 2)
    return path


def test_a_work_folder_left_by_a_killed_run_goes_away():
    leave(backups_folder() / f"work-{installation.name()}-abc" / "database.dump")

    with engine.alone() as mine:
        assert mine
        assert work_folders() == []
    assert (backups_folder() / "demo_reload_20260101_000000.sql.gz").exists()


@pytest.mark.parametrize("hours", [0, 11, 13])
def test_the_work_of_another_installation_stays_until_it_is_surely_over(hours):
    """Two sites can share the folder, and each one sees only its own lock."""
    other = "site-0123456789ab"
    left = [
        leave(backups_folder() / f"work-{other}-abc/database.dump", hours),
        leave(backups_folder() / "work-abc/database.dump", hours),  # of an earlier version
        *(
            leave(place.folder / other / "copies/20260101T000000Z-abcdef/database.dump.1.partial", hours)
            for place in places.folders_of_this_server()
        ),
    ]

    with engine.alone():
        pass

    assert [path.exists() for path in left] == [hours < 12] * 4
    assert engine.SURELY_OVER > jobs.JOB_SECONDS


def test_a_work_folder_says_whose_it_is():
    with engine.work_folder() as folder:
        assert folder.name.startswith(f"work-{installation.name()}-")


def killed_every_night(store, monkeypatch, nights):  # noqa: F811
    """Each run sends the database, and dies before it can clean up."""
    def die(*args):
        raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(engine, "_discard", lambda *args: None)
        patch.setattr(engine, "wrong_sizes", die)
        for night in nights:
            patch.setattr(engine, "new_copy_id", lambda: f"202601{night:02}T000000Z-abcdef")  # noqa: B023
            with pytest.raises(SystemExit):
                make(store)


def test_a_run_killed_every_night_leaves_one_half_copy_and_not_one_a_night(store, monkeypatch):  # noqa: F811
    good = make(store).manifest.copy_id
    other = Store(store.destination, "site-0123456789ab", store.key)
    other.put("copies/20260101T000000Z-abcdef/database.dump", [b"half"], 4)

    killed_every_night(store, monkeypatch, range(1, 5))

    assert set(store.sizes("copies/")) == {
        store.manifest_name(good), store.database_name(good),
        "copies/20260104T000000Z-abcdef/database.dump",
    }
    assert engine.check_copy(store, good) == set()
    assert other.sizes()  # another installation can be at work now


def test_a_half_copy_that_stays_does_not_stop_the_next_one(store, monkeypatch):  # noqa: F811
    killed_every_night(store, monkeypatch, [1])

    def refuse(name):
        raise BackupError(Problem.NOT_ALLOWED)

    monkeypatch.setattr(store, "delete", refuse)

    copy_id = make(store).manifest.copy_id
    assert store.copies() == [copy_id]


def test_a_file_that_goes_away_during_the_copy_is_left_out(local, monkeypatch):  # noqa: F811
    original = local.put

    def put(name, chunks, size):
        if name.startswith("copies/"):
            (files.folder_of("media") / "documents/statute.pdf").unlink(missing_ok=True)
        original(name, chunks, size)

    monkeypatch.setattr(local, "put", put)

    copy = content(local, make(local).manifest.copy_id)

    assert set(copy) == set(FILES) - {"media/documents/statute.pdf"}


def test_a_file_that_changes_during_the_copy_is_the_new_one(local, monkeypatch):  # noqa: F811
    original = local.put

    def put(name, chunks, size):
        if name.startswith("copies/"):
            (files.folder_of("media") / "documents/statute.pdf").write_bytes(b"new statute")
        original(name, chunks, size)

    monkeypatch.setattr(local, "put", put)

    copy = content(local, make(local).manifest.copy_id)

    assert copy["media/documents/statute.pdf"] == b"new statute"


def test_a_file_that_cannot_be_read_stops_the_copy(local, monkeypatch, caplog):  # noqa: F811
    def refuse(path):
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(files, "blocks", refuse)

    assert problem_of(files.survey, "media", "empty.txt", Deadline()) == Problem.FILES
    assert "empty.txt" in caplog.text


def test_an_empty_folder_of_images_is_suspicious(store, site):  # noqa: F811
    good = make(store).manifest.copy_id
    shutil.rmtree(site / "media")

    assert problem_of(make, store) == Problem.EMPTY
    assert store.copies() == [good]


def test_a_site_without_images_has_copies(store, site):  # noqa: F811
    shutil.rmtree(site / "media")

    make(store)
    make(store)

    assert len(store.copies()) == 2


# ── Checks ─────────────────────────────────────────────────────────────────


def stored(store, name):  # noqa: F811
    """The file at the destination, to damage it. (read, write)"""
    if store.destination.leaves_the_server:
        kept, key = store.destination, f"club/{store.folder}{name}"
        return kept, key
    return store.destination.folder / store.folder / name, None


@pytest.fixture()
def damage(store, request):  # noqa: F811
    def work(name, change):
        if store.destination.leaves_the_server:
            kept = request.getfixturevalue("service").files
            key = f"club/{store.folder}{name}"
            if (data := change(kept[key])) is None:
                del kept[key]
            else:
                kept[key] = data
        else:
            path = store.destination.folder / store.folder / name
            if (data := change(path.read_bytes())) is None:
                path.unlink()
            else:
                path.write_bytes(data)

    return work


CHANGES = {
    "one byte": lambda data: data[:-1] + bytes([data[-1] ^ 1]),
    "cut": lambda data: data[:-1],
    "longer": lambda data: data + b"x",
    "missing": lambda data: None,
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_check_finds_a_damaged_file_and_the_next_copy_sends_it_again(store, damage, change):  # noqa: F811
    copy_id = make(store).manifest.copy_id
    photo = next(f for f in store.manifest(copy_id).files if f.path.endswith("ride.jpg"))
    name = store.file_name(photo.sha256)
    damage(name, CHANGES[change])

    wrong = engine.check_copy(store, copy_id)
    assert wrong == {name}

    made = engine.make_copy(store, damaged=wrong)

    assert name in made.sent_names
    assert engine.check_copy(store, copy_id) == set()


@pytest.mark.parametrize("part", ["database_name", "manifest_name"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_check_finds_a_damaged_database_or_list(store, damage, part, change):  # noqa: F811
    copy_id = make(store).manifest.copy_id
    damage(getattr(store, part)(copy_id), CHANGES[change])

    expected = Problem.MISSING if change == "missing" else Problem.DAMAGED
    assert problem_of(engine.check_copy, store, copy_id) == expected


def test_the_partial_checks_read_every_file_once(local, monkeypatch):  # noqa: F811
    copy_id = make(local).manifest.copy_id
    read = []
    monkeypatch.setattr(
        engine, "wrong_content", lambda store, chosen, deadline: read.extend(chosen) or set()  # noqa: F811
    )

    for part in range(5):
        engine.check_copy(local, copy_id, part=part, parts=5)

    assert sorted(f.path for f in read) == sorted(f.path for f in local.manifest(copy_id).files)


def test_a_network_error_is_not_a_damaged_file(cloud, service):  # noqa: F811
    copy_id = make(cloud).manifest.copy_id
    for _attempt in range(3):
        service.answer_once(503, "SlowDown", contains="/files/")

    assert problem_of(engine.check_copy, cloud, copy_id) == Problem.UNREACHABLE


@pytest.mark.parametrize(
    "change",
    [
        {"path": "../../etc/passwd"}, {"path": "/etc/passwd"}, {"path": ""},
        {"root": "home"}, {"path": "a\0b"}, {"more": 1},
    ],
)
def test_a_list_with_a_strange_file_is_refused(local, change):  # noqa: F811
    copy_id = make(local).manifest.copy_id
    path = local.destination.folder / local.folder / local.manifest_name(copy_id)
    values = json.loads(path.read_text())
    values["files"][0].update(change)
    path.write_text(json.dumps(values))

    assert problem_of(local.manifest, copy_id) == Problem.DAMAGED


def test_a_list_of_a_newer_format_says_so(local):  # noqa: F811
    copy_id = make(local).manifest.copy_id
    path = local.destination.folder / local.folder / local.manifest_name(copy_id)
    path.write_text(path.read_text().replace('"format": 1', '"format": 2'))

    assert problem_of(local.manifest, copy_id) == Problem.NEWER


# ── The old copies ─────────────────────────────────────────────────────────


@pytest.fixture()
def five(store, site, monkeypatch):  # noqa: F811
    """Five copies, each one with a file that only it has. The newest first."""
    for number in range(5):
        monkeypatch.setattr(engine, "new_copy_id", lambda: f"2026010{number + 1}T000000Z-abcdef")  # noqa: B023
        (site / "media/number.txt").write_text(f"number {number}")
        make(store)
    return store.copies()


def test_the_newest_copies_stay_with_their_files(store, five):  # noqa: F811
    old = cleaning.delete_old(store, five[0], keep=2)

    assert old == five[2:]
    assert store.copies() == five[:2]
    for number, copy_id in zip((4, 3), five[:2], strict=True):
        assert content(store, copy_id)["media/number.txt"] == f"number {number}".encode()
    # Nothing of the old ones is left
    assert len(store.sizes()) == 2 * 2 + len(set(FILES.values())) + 2


def test_a_damaged_copy_does_not_take_the_place_of_a_good_one(store, five):  # noqa: F811
    old = cleaning.delete_old(store, five[0], keep=2, damaged=[five[1], five[4]])

    assert store.copies() == [five[0], five[1], five[2]]
    assert old == five[3:]


def test_nothing_goes_away_without_the_new_copy(store, five):  # noqa: F811
    assert problem_of(cleaning.delete_old, store, "20270101T000000Z-abcdef", keep=1) == (
        Problem.MISSING
    )
    assert store.copies() == five


def test_a_protected_copy_stays_with_its_files(store, five):  # noqa: F811
    before = store.sizes()

    old = cleaning.delete_old(store, five[0], keep=2, protected={five[4], "", "20270101T000000Z-abcdef"})

    assert old == [five[2], five[3]]
    assert store.copies() == [five[0], five[1], five[4]]
    assert engine.wrong_sizes(store, store.manifest(five[4])) == set()
    # A name that is not there does not keep the files of the others.
    assert len([n for n in store.sizes() if n.startswith("files/")]) < len(
        [n for n in before if n.startswith("files/")]
    )


def test_the_new_copy_stays_also_when_the_clock_goes_back(store, five):  # noqa: F811
    cleaning.delete_old(store, five[4], keep=1)

    assert store.copies() == [five[4]]


def test_with_a_list_that_cannot_be_read_no_file_goes_away(store, five, damage):  # noqa: F811
    before = set(store.sizes("files/"))
    damage(store.manifest_name(five[1]), CHANGES["one byte"])

    cleaning.delete_old(store, five[0], keep=2)

    assert set(store.sizes("files/")) == before


def test_what_is_not_of_this_engine_stays(store, five, service):  # noqa: F811
    if store.destination.leaves_the_server:
        others = [f"club/{store.folder}files/notes.txt", "club/copies/mine", "photo.jpg"]
        service.files.update(dict.fromkeys(others, b"mine"))
    else:
        others = [f"{store.folder}files/notes.txt", f"{store.folder}copies/mine", "photo.jpg"]
        for name in others:
            (store.destination.folder / name).write_bytes(b"mine")

    cleaning.delete_old(store, five[0], keep=1)
    key_name = recovery_key.name_of(store.key) if store.key else ""
    cleaning.delete_all(store.destination, INSTALLATION, key_name)

    assert store.sizes() == {}
    if store.destination.leaves_the_server:
        assert set(service.files) == set(others)
    else:
        assert all((store.destination.folder / name).exists() for name in others)


def test_a_damaged_copy_stays_until_there_are_enough_good_ones(store):  # noqa: F811
    damaged = make(store).manifest.copy_id
    first, second = make(store).manifest.copy_id, make(store).manifest.copy_id

    assert cleaning.delete_old(store, second, keep=3, damaged={damaged}) == []
    assert cleaning.delete_old(store, second, keep=2, damaged={damaged}) == [damaged]
    assert store.copies() == [second, first]


def test_two_folders_with_one_file_behind_a_link_are_not_apart():
    mine, safety = places.local_store(), places.safety_store()
    make(mine), make(safety)
    cleaning.check_apart(safety, mine.destination)
    photo = next(name for name in mine.sizes("files/"))
    path, other = (s.destination.folder / s.folder / photo for s in (mine, safety))
    path.unlink()
    path.symlink_to(other)

    assert problem_of(cleaning.check_apart, safety, mine.destination) == Problem.OTHER
    # The other way round only the link would go.
    cleaning.check_apart(mine, safety.destination)


def test_parts_of_an_interrupted_copy_go_away(store, five):  # noqa: F811
    store.put("copies/20260101T120000Z-abcdef/database.dump", [b"half"], 4)

    cleaning.delete_old(store, five[0], keep=5)

    assert len(store.sizes("copies/")) == 10
