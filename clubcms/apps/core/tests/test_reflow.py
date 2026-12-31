"""
A page fits the screen of a small phone, without scrolling sideways (WCAG 1.4.10).

These are the causes that a stylesheet shows on its own. Whether a whole page fits
needs a browser.
"""

import re

import pytest

from .css_page import CSS, Page, _read
from .test_theme_contrast import every_theme

PHONE = 320
# The container of a page leaves 24 px on each side.
ROOM = PHONE - 48
SHEETS = ["base.css", *(str(one.relative_to(CSS)) for one in CSS.glob("themes/*/main.css"))]

BUTTONS = """<html><body><main>
<a class="btn btn-primary one">Join</a>
<a class="btn btn-block wide">Join</a>
<div class="aid-card__actions"><a class="btn card">Join</a></div>
</main></body></html>"""


@pytest.mark.parametrize("sheet", SHEETS)
def test_no_column_is_wider_than_a_small_phone(sheet):
    too_wide = [
        f"{selector} {least}px"
        for selector, declarations in _read(sheet, width=PHONE)
        for least in re.findall(
            r"minmax\((\d+)px", declarations.get("grid-template-columns", "")
        )
        if int(least) > ROOM
    ]

    assert not too_wide


@every_theme
def test_a_long_button_goes_on_two_lines_on_a_phone(slug):
    phone, wide = (Page(slug, "light", BUTTONS, width=width) for width in (PHONE, 1280))

    for button in phone.soup.select(".btn"):
        assert phone.property(button, "white-space") == "normal"
    one, *in_a_box = wide.soup.select(".btn")
    assert wide.property(one, "white-space") == "nowrap"
    for button in in_a_box:
        assert wide.property(button, "white-space") == "normal"


@every_theme
def test_the_fields_of_a_group_do_not_make_it_wider(slug):
    page = Page(slug, "light", "<html><body><fieldset></fieldset></body></html>")

    assert page.property(page.soup.fieldset, "min-width") == "0"


@every_theme
@every_theme
@every_theme
@pytest.mark.parametrize("height", ["50vh", "75vh", "100vh"])
@every_theme
