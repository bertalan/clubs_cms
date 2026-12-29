"""
English is the source language: its catalog may only adapt an example to
English readers. Any other difference is a wrong guess of makemessages, which
once turned "Reject" into "Subject".
"""

from pathlib import Path

import polib

CATALOG = Path(__file__).resolve().parents[3] / "locale" / "en" / "LC_MESSAGES" / "django.po"

# Start of the strings whose example differs on purpose.
ADAPTED = (
    "Include country prefix. Example:",
    "Name and phone number to call in case of emergency. Example:",
    "Street address. Example:",
    "Two-letter province code. Example:",
    "5-digit postal code. Example:",
    "Describe your situation. Max 5 000 characters.",
)


def test_english_shows_the_source_strings():
    changed = {
        entry.msgid: entry.msgstr
        for entry in polib.pofile(str(CATALOG))
        if entry.msgstr
        and entry.msgstr != entry.msgid
        and not entry.msgid.startswith(ADAPTED)
    }

    assert changed == {}
