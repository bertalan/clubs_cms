"""The libraries of others in static/vendor: the published files, with their licence."""

import base64
import hashlib
import re

import pytest
from django.conf import settings

VENDOR = settings.BASE_DIR / "static" / "vendor"
DOCUMENT = settings.BASE_DIR / "THIRD-PARTY.md"

# What we left out of each file, put back. The rest is as published.
CHANGES = {
    # The older format of each font.
    "fontawesome/css/all.min.css": lambda text: re.sub(
        r'(url\(\.\./webfonts/[\w-]+)\.woff2\) format\("woff2"\)',
        r'\g<0>,\1.ttf) format("truetype")',
        text,
    ),
    # The address of a file for developers.
    "leaflet/leaflet.js": lambda text: text + "//# sourceMappingURL=leaflet.js.map",
}


# The checksums that the projects publish for the pages that load these files.
@pytest.mark.parametrize(
    "name, published",
    [
        (
            "fontawesome/css/all.min.css",
            "sha512-Evv84Mr4kqVGRNSgIGL/F/aIDqQb7xQ2vcrdIwxfjThSH8CSR7PBEakCr51Ck+w+"
            "/U6swU2Im1vVX0SVk9ABhg==",
        ),
        (
            "leaflet/leaflet.css",
            "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=",
        ),
        ("leaflet/leaflet.js", "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="),
    ],
)
def test_the_files_are_the_published_ones(name, published):
    text = (VENDOR / name).read_bytes().decode()
    original = CHANGES.get(name, str)(text).encode()

    algorithm, _, checksum = published.partition("-")
    assert base64.b64encode(hashlib.new(algorithm, original).digest()).decode() == checksum


@pytest.mark.parametrize("folder", sorted(path.name for path in VENDOR.iterdir()))
def test_every_library_has_its_licence_beside_it(folder):
    assert list((VENDOR / folder).glob("LICENSE*"))


def test_the_document_lists_every_library_and_font():
    text = DOCUMENT.read_text(encoding="utf-8")
    folders = [f"static/vendor/{path.name}/" for path in VENDOR.iterdir()]
    folders += [
        f"themes/{path.parent.name}/fonts/"
        for path in (settings.BASE_DIR / "themes").glob("*/fonts")
    ]

    assert [folder for folder in folders if folder not in text] == []
