"""
A page fits the screen of a small phone, without scrolling sideways (WCAG 1.4.10).

These are the causes that a stylesheet shows on its own. Whether a whole page fits
needs a browser.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings

from .css_page import CSS, Page, _read
from .test_theme_contrast import every_theme

PHONE = 320
# The container of a page leaves 24 px on each side.
ROOM = PHONE - 48
SHEETS = ["base.css", *(str(one.relative_to(CSS)) for one in CSS.glob("themes/*/main.css"))]

MENU = """<html><body><header><nav class="site-nav"><div class="container">
<a class="site-nav__logo" href="/">Club</a>
<button class="site-nav__toggle"></button>
<div class="site-nav__links {state}" id="nav-links"><a href="/">News</a></div>
</div></nav></header></body></html>"""

NAVBAR = Path(settings.BASE_DIR) / "templates" / "includes" / "navbar.html"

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
def test_the_menu_is_a_button_until_it_fits(slug):
    """With the names of a club and of its pages it asks for more than a tablet."""
    for width, menu, button in ((PHONE, "none", "flex"), (1023, "none", "flex"), (1024, "flex", "none")):
        page = Page(slug, "light", MENU.format(state=""), width=width)

        assert page.property(page.soup.find(id="nav-links"), "display") == menu
        shown = page.property(page.soup.button, "display")
        assert (shown == "none") == (button == "none"), (width, shown)


@every_theme
def test_the_open_menu_moves_inside_the_screen(slug):
    page = Page(slug, "light", MENU.format(state="open"), width=PHONE)
    menu = page.soup.find(id="nav-links")

    # The script of the navigation measures the room.
    assert "var(--menu-room" in page.style(menu)["max-height"]
    assert page.property(menu, "overflow-y") == "auto"
    # Without this a control above comes back under the header that stays (2.4.11).
    assert page.property(menu.a, "scroll-margin-top") == "calc(-1 * 0px)"


def test_tab_goes_round_in_the_open_menu():
    """Read in the source of the script: the test image has no JavaScript runtime."""
    script = NAVBAR.read_text()
    trap = script.partition("e.key !== 'Tab'")

    # From the button of the menu too, that is outside the menu.
    assert trap[0].rstrip().endswith(
        "navToggle.parentElement.addEventListener('keydown', function(e) {\n            if ("
    )
    # The links of a closed submenu cannot have the focus: the last one is not there.
    assert "getClientRects().length" in trap[2].partition("var first")[0]


@every_theme
@pytest.mark.parametrize("height", ["50vh", "75vh", "100vh"])
@every_theme
