"""The check digits of an IBAN. No list of banks, and nothing leaves the site."""

import re

_SHAPE = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")


def tidy_iban(value):
    """Without the spaces that people write every four characters."""
    return "".join(value.split()).upper()


def is_an_iban(value):
    """Whether the two digits after the country agree with the others, as ISO 13616 says."""
    if not _SHAPE.fullmatch(value):
        return False
    digits = "".join(str(int(character, 36)) for character in value[4:] + value[:4])
    return int(digits) % 97 == 1
