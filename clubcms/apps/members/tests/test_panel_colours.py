"""
The notes on the page of a member and of a request can be read, also in the dark look.

The pale grounds of the panel (``-50``) stay pale in the dark look, where a text without a
colour of its own is white. The full tones (``-100``) are for lines and icons: on a pale
ground or on white they are under 4.5:1.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings

PANELS = Path(settings.BASE_DIR) / "templates/admin/members/panels"
STYLE = re.compile(r'style="([^"]*)"')
DARK_TEXT = "color: var(--w-color-grey-600)"


@pytest.mark.parametrize("name", ["card_actions.html", "pending_request.html", "request_actions.html"])
def test_the_notes_can_be_read(name):
    styles = [
        [part.strip() for part in style.split(";")]
        for style in STYLE.findall((PANELS / name).read_text())
    ]

    pale = [style for style in styles if re.search(r"background: var\(--w-color-\w+-50\)", str(style))]
    full = [part for style in styles for part in style if re.match(r"color: .*-100\)", part)]

    assert pale and all(DARK_TEXT in style for style in pale)
    assert full == []
