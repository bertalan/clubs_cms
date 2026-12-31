"""Phone numbers written by hand, that somebody else has to call."""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

# Spaces, dots, dashes, slashes and brackets are as people write them. Then an extension:
# "x12", "#12", "ext. 12", "int. 12", "interno 12", "app. 12", "poste 12".
PHONE = re.compile(
    r"(?P<number>\(?\+?[0-9(][0-9 ()./-]*)"
    r"(?:[ ,;]*(?:x|#|(?:ext|int|app|poste)[a-z]*\.?) *[0-9]{1,6})?",
    re.IGNORECASE,
)
# The longest international number has 15 digits, without the "00" in front.
DIGITS = range(5, 18)


def phone_link(text):
    """The address that calls the number, or nothing if *text* is not a number."""
    # A field has 30 characters at most. A much longer text would keep the search busy.
    match = len(text) <= 50 and PHONE.fullmatch(text.strip())
    if not match:
        return ""
    digits = re.sub(r"[^0-9]", "", match["number"])
    if len(digits) not in DIGITS:
        return ""
    return f"tel:{'+' if '+' in match['number'] else ''}{digits}"


def validate_phone(text):
    if not phone_link(text):
        raise ValidationError(
            _("Write a phone number, for example +39 333 1234567."), code="phone"
        )
