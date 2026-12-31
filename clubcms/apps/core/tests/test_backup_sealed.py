"""The recovery key, and the encryption of the copies that leave the server."""

import re

import pytest

from apps.core.backups import recovery_key, sealed
from apps.core.backups.problems import BackupError, Problem

KEY = bytes(range(20))
NAME = "copies/20261230T020000Z-abc123/database"


def seal(data, key=KEY, name=NAME, piece=7):
    pieces = [data[i : i + piece] for i in range(0, len(data), piece)]
    return b"".join(sealed.seal(pieces, key, name))


def unseal(data, key=KEY, name=NAME, piece=11):
    pieces = (data[i : i + piece] for i in range(0, len(data), piece))
    return b"".join(sealed.unseal(pieces, key, name))


@pytest.fixture(autouse=True)
def small_chunks(monkeypatch):
    monkeypatch.setattr(sealed, "CHUNK", 16)


# ── The recovery key ───────────────────────────────────────────────────────


def test_each_key_is_new_and_comes_back_from_the_paper():
    first, second = recovery_key.new(), recovery_key.new()

    assert first != second
    for key in (first, second):
        text = recovery_key.show(key)
        assert re.fullmatch(r"([A-Z2-7]{4}-){8}[A-Z2-7]{4}", text)
        assert recovery_key.read(text) == key


def test_the_key_can_be_typed_without_care():
    text = recovery_key.show(KEY)

    assert recovery_key.read(f"  {text.lower().replace('-', ' ')}\n") == KEY
    # Not in the alphabet of the key, but they look like letters that are.
    assert recovery_key.read(text.replace("O", "0").replace("I", "1").replace("B", "8")) == KEY


@pytest.mark.parametrize("change", ["", "ABCD", "letter", "swap", "ü"])
def test_a_key_with_a_mistake_is_noticed(change):
    text = recovery_key.show(KEY)
    wrong = {
        "": "",
        "ABCD": "ABCD",
        "letter": ("B" if text[5] != "B" else "C").join([text[:5], text[6:]]),
        "swap": text[5:10] + text[:5] + text[10:],
        "ü": "ü" + text[1:],
    }[change]

    with pytest.raises(recovery_key.NotAKey):
        recovery_key.read(wrong)


def test_the_name_of_a_key_does_not_tell_the_key():
    assert re.fullmatch(r"[0-9a-f]{12}", recovery_key.name_of(KEY))
    assert recovery_key.name_of(KEY) == recovery_key.name_of(KEY)
    assert recovery_key.name_of(KEY) != recovery_key.name_of(KEY[::-1])
    assert KEY.hex()[:12] != recovery_key.name_of(KEY)


# ── The encryption ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("size", [0, 1, 15, 16, 17, 32, 33, 1000])
def test_what_is_sealed_can_be_read_again(size):
    data = bytes(i % 251 for i in range(size))

    box = seal(data)

    assert unseal(box) == data
    assert len(box) == sealed.sealed_size(size)
    if size >= 15:
        assert data[:15] not in box


def test_the_same_data_never_looks_the_same():
    assert seal(b"photo") != seal(b"photo")


def test_another_key_opens_nothing():
    with pytest.raises(BackupError) as error:
        unseal(seal(b"x" * 100), key=KEY[::-1])
    assert error.value.problem == Problem.DAMAGED


def test_a_file_cannot_take_the_place_of_another():
    box = seal(b"x" * 100)

    with pytest.raises(BackupError):
        unseal(box, name=NAME.replace("abc123", "abc124"))


@pytest.mark.parametrize("position", [0, 7, 8, 39, 40, 60, -1])
def test_one_changed_byte_is_noticed(position):
    box = bytearray(seal(b"x" * 100))
    box[position] ^= 1

    with pytest.raises(BackupError) as error:
        unseal(bytes(box))
    assert error.value.problem == Problem.DAMAGED


def test_a_shorter_or_longer_file_is_noticed():
    data = b"x" * 100
    box = seal(data)
    whole_chunks = 40 + 32 * 3

    for wrong in (b"", box[:8], box[:40], box[:whole_chunks], box[:-1], box + b"x", box + box):
        with pytest.raises(BackupError):
            unseal(wrong)


def test_chunks_in_another_order_are_noticed():
    box = seal(b"a" * 16 + b"b" * 16 + b"c" * 16)
    head, first, second, last = box[:40], box[40:72], box[72:104], box[104:]

    with pytest.raises(BackupError):
        unseal(head + second + first + last)


def test_a_newer_format_says_so():
    box = seal(b"x")

    with pytest.raises(BackupError) as error:
        unseal(box[:7] + b"\x02" + box[8:])
    assert error.value.problem == Problem.NEWER


def test_the_format_does_not_change(monkeypatch):
    """A copy made today must open in some years. Never change this value."""
    monkeypatch.undo()
    monkeypatch.setattr(sealed.os, "urandom", lambda size: bytes(size))

    box = b"".join(sealed.seal([b"ClubCMS"], KEY, "files/ab/abcd"))

    assert box.hex() == FROZEN
    assert b"".join(sealed.unseal([bytes.fromhex(FROZEN)], KEY, "files/ab/abcd")) == b"ClubCMS"


FROZEN = (
    "434c5542434d5301" + "00" * 32 + "d660791b57c735578c86a7c9ffe22aaf0dc1ef5e7442d0"
)
