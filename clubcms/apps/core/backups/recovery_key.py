"""
The key that opens the copies outside the server.

It does not come from SECRET_KEY: who loses the server loses SECRET_KEY too. A person
writes it on paper, so it has only letters and digits that do not look alike, and the last
four characters show a typing mistake.
"""

import base64
import binascii
import hashlib
import secrets

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SIZE = 20  # bytes: 160 bits, 32 characters
LOOK_ALIKE = str.maketrans({"0": "O", "1": "I", "8": "B", "-": "", " ": ""})


class NotAKey(ValueError):
    """The text is not a recovery key: a character is wrong or missing."""


def new():
    return secrets.token_bytes(SIZE)


def show(key):
    """As people see it: nine groups of four characters."""
    text = base64.b32encode(key).decode() + _check(key)
    return "-".join(text[i : i + 4] for i in range(0, len(text), 4))


def read(text):
    text = "".join(text.split()).upper().translate(LOOK_ALIKE)
    try:
        key = base64.b32decode(text[:-4])
    except (binascii.Error, ValueError):
        raise NotAKey from None
    if len(key) != SIZE or text[-4:] != _check(key):
        raise NotAKey
    return key


def _check(key):
    return base64.b32encode(hashlib.sha256(b"clubcms recovery key" + key).digest())[:4].decode()


def derive(key, purpose, salt=None):
    """A key of its own for each use. ``purpose`` and the result never change."""
    return HKDF(SHA256(), 32, salt, b"clubcms backup 1 " + purpose).derive(key)


def name_of(key):
    """
    A public name, the same for the same key. The copies are in a folder with this name,
    so nobody has to try a key to know which copies it opens.
    """
    return derive(key, b"name").hex()[:12]
