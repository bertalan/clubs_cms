"""The two places where a copy can go: a folder of the server and an S3 service."""

import errno
import socket
import stat

import pytest

from apps.core.backups.destinations import Stored, s3
from apps.core.backups.destinations.local import LocalFolder
from apps.core.backups.destinations.s3 import S3, encode_query, signature
from apps.core.backups.problems import BackupError, Problem
from apps.core.tests.fake_s3 import BUCKET, KEY_ID, REGION, SECRET, FakeS3


@pytest.fixture()
def service():
    service = FakeS3()
    yield service
    service.close()


def connect(service, **changes):
    values = {
        "endpoint": service.endpoint, "region": REGION, "bucket": BUCKET,
        "folder": "my club/copies", "key_id": KEY_ID, "secret": SECRET, "waits": (0, 0),
    }
    return S3(**{**values, **changes})


@pytest.fixture(params=["local", "s3"])
def place(request, tmp_path):
    if request.param == "local":
        return LocalFolder(tmp_path / "copies")
    return connect(request.getfixturevalue("service"))


def content(place, name):
    return b"".join(place.fetch(name))


def problem_of(call, *args):
    with pytest.raises(BackupError) as error:
        call(*args)
    return error.value


# ── What every destination does ────────────────────────────────────────────


def test_a_file_goes_and_comes_back(place):
    place.send("files/ab/1", [b"one ", b"file"], 8)
    place.send("files/ab/2", [b""], 0)
    place.send("copies/a", [b"x"], 1)

    assert content(place, "files/ab/1") == b"one file"
    assert content(place, "files/ab/2") == b""
    assert list(place.list("files/")) == [Stored("files/ab/1", 8), Stored("files/ab/2", 0)]
    assert [item.name for item in place.list("files/ab/1")] == ["files/ab/1"]
    assert len(list(place.list())) == 3

    place.delete("files/ab/1")
    place.delete("files/ab/1")

    assert problem_of(content, place, "files/ab/1").problem == Problem.MISSING
    assert [item.name for item in place.list("files/")] == ["files/ab/2"]
    assert list(place.list("nothing/")) == []


def test_a_file_that_does_not_arrive_whole_does_not_exist(place):
    place.send("files/ab/1", [b"before"], 6)

    def broken():
        yield b"half"
        raise RuntimeError

    with pytest.raises(RuntimeError):
        place.send("files/ab/1", broken(), 100)
    with pytest.raises(RuntimeError):
        place.send("files/ab/2", broken(), 100)
    with pytest.raises(ValueError):
        place.send("files/ab/3", [b"half"], 100)

    assert content(place, "files/ab/1") == b"before"
    assert [item.name for item in place.list()] == ["files/ab/1"]


@pytest.mark.parametrize("name", ["../x", "/etc/x", "a/../../x", "a//b", "a/.hidden", "", "a b"])
def test_a_name_never_leaves_the_folder(place, name):
    with pytest.raises(ValueError):
        place.send(name, [b"x"], 1)
    with pytest.raises(ValueError):
        place.delete(name)
    with pytest.raises(ValueError):
        content(place, name)


def test_the_test_leaves_nothing(place):
    place.test()

    assert list(place.list()) == []


# ── The folder of the server ───────────────────────────────────────────────


def test_only_the_site_reads_the_folder(tmp_path):
    place = LocalFolder(tmp_path / "private/copies")

    place.send("files/ab/1", [b"x"], 1)

    for path in (tmp_path / "private").rglob("*"):
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600)
    assert stat.S_IMODE((tmp_path / "private").stat().st_mode) == 0o700


def test_a_full_disk_is_a_problem_with_a_name(tmp_path, monkeypatch):
    place = LocalFolder(tmp_path)

    def full(_descriptor):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("apps.core.backups.destinations.local.os.fsync", full)

    error = problem_of(place.send, "files/ab/1", [b"x"], 1)
    assert (error.problem, error.detail) == (Problem.DISK, "ENOSPC")
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []


def test_what_a_killed_run_left_is_not_a_file(tmp_path):
    place = LocalFolder(tmp_path)
    place.send("files/ab/1", [b"x"], 1)
    (tmp_path / "files/ab/2.1234.partial").write_bytes(b"half")

    assert [item.name for item in place.list()] == ["files/ab/1"]


# ── S3: the signature ──────────────────────────────────────────────────────


EXAMPLE = {
    "host": "examplebucket.s3.amazonaws.com",
    "x-amz-date": "20130524T000000Z",
    "x-amz-content-sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
}


@pytest.mark.parametrize(
    ("method", "path", "query", "headers", "expected"),
    [
        (
            "GET", "/test.txt", {}, {"range": "bytes=0-9"},
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        ),
        (
            "PUT", "/test%24file.text", {},
            {
                "date": "Fri, 24 May 2013 00:00:00 GMT",
                "x-amz-storage-class": "REDUCED_REDUNDANCY",
                "x-amz-content-sha256":
                    "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072",
            },
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
        ),
        (
            "GET", "/", {"lifecycle": ""}, {},
            "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543",
        ),
        (
            "GET", "/", {"prefix": "J", "max-keys": 2}, {},
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7",
        ),
    ],
)
def test_the_signature_is_the_one_in_the_documentation_of_aws(
    method, path, query, headers, expected
):
    headers = {**EXAMPLE, **headers}

    names, code = signature(
        method, path, encode_query(query), headers, headers["x-amz-content-sha256"],
        region="us-east-1", secret="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    )

    assert names == ";".join(sorted(headers))
    assert code == expected


@pytest.mark.parametrize(
    ("bucket", "address"),
    [
        ("club", "https://club.s3.eu-south-1.amazonaws.com/x/a"),
        ("my.club", "https://s3.eu-south-1.amazonaws.com/my.club/x/a"),
    ],
)
def test_without_an_address_the_service_is_amazon(bucket, address):
    place = S3(bucket=bucket, region="eu-south-1", key_id="a", secret="b", folder="/x/")

    assert str(place._request("GET", "x/a", None, b"", 0).url) == address


# ── S3: large files ────────────────────────────────────────────────────────


@pytest.fixture()
def small_parts(monkeypatch):
    monkeypatch.setattr(s3, "PART", 10)


@pytest.mark.parametrize("size", [9, 10, 11, 20, 35])
def test_a_large_file_goes_in_parts(service, small_parts, size):
    place, data = connect(service), bytes(range(size))

    place.send("files/ab/1", [data[:3], data[3:]], size)

    assert content(place, "files/ab/1") == data
    assert list(place.list()) == [Stored("files/ab/1", size)]
    assert service.uploads == {}
    puts = [path for method, path in service.requests if method == "PUT"]
    assert len(puts) == -(-size // 10)


def test_an_interrupted_upload_leaves_no_parts(service, small_parts):
    place = connect(service)

    def broken():
        yield bytes(25)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        place.send("files/ab/1", broken(), 100)

    assert (service.uploads, service.files) == ({}, {})


# ── S3: a bad network ──────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [500, 503, 429])
def test_a_request_is_tried_again(service, status):
    service.answer_once(status, "SlowDown")

    connect(service).send("files/ab/1", [b"x"], 1)

    assert list(service.files.values()) == [b"x"]


def test_a_part_is_tried_again(service, small_parts):
    service.answer_once(500, "InternalError", method="PUT", contains="partNumber=2")
    place = connect(service)

    place.send("files/ab/1", [bytes(25)], 25)

    assert content(place, "files/ab/1") == bytes(25)


@pytest.mark.parametrize("arrived", [True, False])
def test_the_last_answer_of_an_upload_is_lost(service, small_parts, arrived):
    """The second request finds no upload: only the file says if the first one worked."""

    def lost(request):
        if request.command != "POST" or "uploadId" not in request.path:
            return False
        service.faults.remove(lost)
        parts = service.uploads.pop(request.query["uploadId"])
        if arrived:
            service.files[request.key] = b"".join(parts[number] for number in sorted(parts))
        request.connection.shutdown(socket.SHUT_RDWR)
        request.close_connection = True
        return True

    place = connect(service)
    place.send("files/ab/1", [b"earlier"], 7)
    service.faults.append(lost)

    if arrived:
        place.send("files/ab/1", [bytes(25)], 25)
        assert content(place, "files/ab/1") == bytes(25)
    else:
        assert problem_of(place.send, "files/ab/1", [bytes(25)], 25).problem == Problem.MISSING


@pytest.mark.parametrize("endpoint", ["https://1.2.3.999", f"https://{'a' * 64}.example.com"])
def test_an_address_that_nobody_can_have(service, endpoint):
    """From the command line nothing has checked it before."""

    def test():
        connect(service, endpoint=endpoint, waits=()).test()

    assert problem_of(test).problem == Problem.UNREACHABLE


def test_a_download_goes_on_from_where_it_broke(service):
    place, data = connect(service), bytes(range(256)) * 100
    place.send("files/ab/1", [data], len(data))
    service.cut_once(1000)

    assert content(place, "files/ab/1") == data


def test_a_service_that_does_not_answer(service):
    place = connect(service)
    service.close()

    error = problem_of(place.send, "files/ab/1", [b"x"], 1)

    assert (error.problem, error.detail) == (Problem.UNREACHABLE, "ConnectError")


def test_a_service_that_always_fails(service):
    for _time in range(3):
        service.answer_once(503, "SlowDown")

    error = problem_of(connect(service).send, "files/ab/1", [b"x"], 1)

    assert (error.problem, error.detail) == (Problem.UNREACHABLE, "HTTP 503 SlowDown")


# ── S3: errors in plain words ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"secret": "wrong"}, Problem.REFUSED),
        ({"key_id": "wrong"}, Problem.REFUSED),
        ({"bucket": "another"}, Problem.NO_BUCKET),
        ({"region": "us-east-1"}, Problem.REGION),
    ],
)
def test_a_wrong_setting_says_which_one(service, changes, problem):
    error = problem_of(connect(service, **changes).test)

    assert error.problem == problem
    assert SECRET not in str(error) and "private text" not in str(error)


@pytest.mark.parametrize(
    ("status", "code", "problem"),
    [
        (403, "AccessDenied", Problem.NOT_ALLOWED),
        (403, "RequestTimeTooSkewed", Problem.CLOCK),
        (507, "", Problem.FULL),
        (403, "", Problem.NOT_ALLOWED),
        (400, "Something<b>", Problem.ANSWER),
        (302, "", Problem.ANSWER),
    ],
)
def test_an_error_of_the_service_has_a_name(service, status, code, problem):
    service.answer_once(status, code)

    error = problem_of(connect(service).send, "files/ab/1", [b"x"], 1)

    assert error.problem == problem
    assert "<" not in error.detail


@pytest.mark.parametrize("missing", ["DELETE", "GET"])
def test_the_test_finds_a_missing_permission(service, missing):
    service.answer_once(403, "AccessDenied", method=missing)

    assert problem_of(connect(service).test).problem == Problem.NOT_ALLOWED


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Welcome</html",
        b"",
        b'<!DOCTYPE x [<!ENTITY a "b">]><ListBucketResult>&a;</ListBucketResult>',
        b"<ListBucketResult><Contents><Key>other/file</Key><Size>1</Size></Contents></ListBucketResult>",
        b"<ListBucketResult><IsTruncated>true</IsTruncated></ListBucketResult>",
    ],
)
def test_a_strange_list_is_refused(service, body):
    service.faults.append(lambda request: request.answer(200, body) or True)

    assert problem_of(lambda: list(connect(service).list())).problem == Problem.ANSWER


def test_a_long_list_comes_in_pages(service):
    service.page = 2
    place = connect(service)
    for number in range(5):
        place.send(f"files/ab/{number}", [b"x"], 1)
    service.files["someone else"] = b"y"

    assert [item.name for item in place.list("files/")] == [f"files/ab/{n}" for n in range(5)]
