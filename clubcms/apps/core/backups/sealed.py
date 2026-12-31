"""
The encryption of the files that leave the server. docs/backups.md describes the format.

    8 bytes    "CLUBCMS" and the version of the format, 1
    32 bytes   salt, random for each file
    then the data in pieces of 1 MiB, each one 16 bytes longer once encrypted

AES-256-GCM with a key for each file, HKDF-SHA256 of the recovery key and the salt. The
nonce is the number of the piece (11 bytes) and a byte that is 1 only in the last one, so a
piece that is missing, moved or added is noticed. The name of the file is authenticated
too: the service cannot give a file in place of another.

Only one piece at a time is in memory.
"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from apps.core.backups.problems import BackupError, Problem
from apps.core.backups.recovery_key import derive

MAGIC = b"CLUBCMS"
VERSION = 1
SALT = 32
TAG = 16
CHUNK = 1024 * 1024


def seal(chunks, key, name):
    """The encrypted form of ``chunks``, as an iterator of bytes."""
    salt = os.urandom(SALT)
    cipher = _cipher(key, salt)
    yield MAGIC + bytes([VERSION]) + salt
    for number, last, piece in _pieces(chunks, CHUNK):
        yield cipher.encrypt(_nonce(number, last), piece, name.encode())


def unseal(chunks, key, name):
    """
    The data that ``seal`` encrypted. Raise ``BackupError`` if anything is not as it was.

    The first pieces come out before the last one is checked, so nobody may use them until
    the iterator ends.
    """
    chunks = iter(chunks)
    head, rest = _take(chunks, len(MAGIC) + 1 + SALT)
    if len(head) < len(MAGIC) + 1 + SALT or not head.startswith(MAGIC):
        raise BackupError(Problem.DAMAGED, "not an encrypted copy")
    version = head[len(MAGIC)]
    if version != VERSION:
        problem = Problem.NEWER if version > VERSION else Problem.DAMAGED
        raise BackupError(problem, f"format {version}")
    cipher = _cipher(key, head[-SALT:])

    def following():
        yield rest
        yield from chunks

    for number, last, piece in _pieces(following(), CHUNK + TAG):
        try:
            yield cipher.decrypt(_nonce(number, last), piece, name.encode())
        except InvalidTag:
            raise BackupError(Problem.DAMAGED, f"piece {number}") from None


def sealed_size(size):
    pieces = max(1, -(-size // CHUNK))
    return len(MAGIC) + 1 + SALT + size + pieces * TAG


def _cipher(key, salt):
    return AESGCM(derive(key, b"file", salt))


def _nonce(number, last):
    return number.to_bytes(11, "big") + bytes([last])


def _take(chunks, size):
    """The first ``size`` bytes, and what came with them."""
    data = b""
    while len(data) < size and (chunk := next(chunks, None)) is not None:
        data += chunk
    return data[:size], data[size:]


def _pieces(chunks, size):
    """(number, is the last one, piece): all of ``size`` bytes but the last one."""
    waiting, number = bytearray(), 0
    for chunk in chunks:
        waiting += chunk
        while len(waiting) > size:
            yield number, False, bytes(waiting[:size])
            del waiting[:size]
            number += 1
    yield number, True, bytes(waiting)
