"""
A page fits the screen of a small phone, without scrolling sideways (WCAG 1.4.10).

These are the causes that a stylesheet shows on its own. Whether a whole page fits
needs a browser.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings

from .css_page import CSS, PIECE, Page, _blocks, _read, declared
from .test_theme_contrast import MENU_SAMPLE, every_theme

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

HERO = """<html><body><main><section class="block-hero-{name}" data-height="{height}">
<div class="block-hero-{name}__overlay"><div class="container">
<div class="block-hero-{name}__content">Text</div>
</div></div></section></main></body></html>"""


PARTNERS = '<html><body><main><div class="home-partners__grid"></div></main></body></html>'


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


def test_the_maintenance_page_of_the_panel_fits_a_phone():
    """Each column says how narrow it can be: alone, 1fr is as wide as its longest word."""
    page = Path(settings.BASE_DIR) / "templates" / "website" / "admin" / "maintenance.html"
    grids = re.findall(r"grid-template-columns: (.+);", page.read_text())

    assert len(grids) == 2
    for columns in grids:
        assert "fr" not in re.sub(r"minmax\((0|min\(\d+px, 100%\)), 1fr\)", "", columns)


@every_theme
@pytest.mark.parametrize("width", [PHONE, 390, 1024, 1280])
def test_the_name_of_a_partner_has_room_for_a_long_word(slug, width):
    """In a fixed number of columns the word is cut, however narrow they become."""
    page = Page(slug, "light", PARTNERS, width=width)
    columns = page.property(page.soup.main.div, "grid-template-columns")

    assert re.match(r"repeat\(auto-fi(t|ll), minmax\(", columns)


def _pixels(size, letter):
    """A size in rem and vw on a small phone, for the size of a letter that the reader chose."""
    plain = re.sub(
        r"([\d.]+)(rem|vw|px)\b",
        lambda one: str(float(one[1]) * {"rem": letter, "vw": PHONE / 100, "px": 1}[one[2]]),
        size,
    )
    assert re.fullmatch(r"(?:clamp|min|max|[\d.,()\s])+", plain), size
    return eval(  # noqa: S307 - numbers and three functions, checked above
        plain, {"min": min, "max": max, "clamp": lambda least, wish, most: max(least, min(wish, most))}
    )


def _room_at_the_sides(padding):
    """The left and right of a padding with two, three or four values."""
    values = re.findall(r"(?:\w+\((?:[^()]|\([^()]*\))*\)|\S+)", padding)
    return values[1:2] * 2 if len(values) < 4 else [values[1], values[3]]


@every_theme
@pytest.mark.parametrize(
    "block",
    [
        ".page-home__spotlight-copy-inner",
        ".page-home__spotlight-copy-text",
        ".page-home__spotlight-stats",
        ".page-home__spotlight-cta",
        ".page-home__spotlight-cta-inner",
        ".page-home__section-copy",
        ".page-home__section-inner",
        ".page-home__card-body",
    ],
)
def test_no_word_makes_a_block_of_the_home_page_wider(slug, block):
    """A column that says nothing, or only 1fr, is as wide as its longest word."""
    columns = declared(block, slug, width=PHONE)["grid-template-columns"]

    assert columns == "minmax(0, 1fr)"


@every_theme
def test_large_letters_leave_room_for_a_word_on_the_home_page(slug):
    """With the letters at 200% a word of the title, and of a button, stays whole (WCAG 1.4.4)."""
    title = declared(".block-hero-video__title", slug, width=PHONE)["font-size"]
    sides = [
        value
        for block in (".page-home__hero-panel", ".block-hero-video__content")
        for value in _room_at_the_sides(declared(block, slug, width=PHONE).get("padding", "0 0"))
    ]
    sides += [declared(".container", slug, width=PHONE)["padding-inline"]] * 2
    button = _room_at_the_sides(declared(".btn", slug, width=PHONE)["padding"])

    for size in (title, *sides, *button):
        # The same as with usual letters, or close to it, and never twice as much.
        assert _pixels(size, 32) <= _pixels(size, 16) * 1.35, size
    assert sum(_pixels(size, 32) for size in sides) <= PHONE * 0.4


@pytest.mark.parametrize("slug", ["velocity", "clubs"])
def test_a_name_in_capital_letters_keeps_its_words(slug):
    name = declared(".site-nav__logo", slug, width=PHONE)["font-size"]

    assert _pixels(name, 16) == 24
    assert _pixels(name, 32) <= 32


def _where_words_are_cut(blocks, around=""):
    for prelude, content in blocks:
        if content is not None:
            yield from _where_words_are_cut(content, f"{around} {prelude}")
        elif re.fullmatch(r"(-webkit-)?hyphens:\s*auto", prelude):
            yield around


@pytest.mark.parametrize("sheet", SHEETS)
def test_only_long_words_are_cut(sheet):
    """Safari has no limit for the length of a word, and would cut the short ones too."""
    text = re.sub(r"/\*.*?\*/", "", (CSS / sheet).read_text(), flags=re.DOTALL)
    places = _where_words_are_cut(_blocks(iter(PIECE.findall(text))))

    assert [one for one in places if "@supports (hyphenate-limit-chars:" not in one] == []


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


def test_the_portrait_of_zen_leaves_the_width_of_a_phone_to_the_text():
    member = (
        '<div class="block-team-member"><div class="block-team-member__photo"></div>'
        '<div class="block-team-member__bio">Communications</div></div>'
    )
    columns = {}
    for width in (PHONE, 1280):
        page = Page("zen", "light", f"<html><body>{member}</body></html>", width=width)
        bio = page.soup.select_one(".block-team-member__bio")
        columns[width] = page.property(bio, "grid-column")

    assert columns == {PHONE: "1", 1280: "2"}


@every_theme
def test_the_menu_is_a_button_until_it_fits(slug):
    """With the names of a club and of its pages it asks for more than a tablet."""
    for width, menu, button in ((PHONE, "none", "flex"), (1023, "none", "flex"), (1024, "flex", "none")):
        page = Page(slug, "light", MENU.format(state=""), width=width)

        assert page.property(page.soup.find(id="nav-links"), "display") == menu
        shown = page.property(page.soup.button, "display")
        assert (shown == "none") == (button == "none"), (width, shown)


@every_theme
def test_a_very_long_name_does_not_go_on_the_menu_button(slug):
    page = Page(slug, "light", MENU.format(state=""), width=PHONE)
    [name] = page.soup.select(".site-nav__logo")

    assert page.property(name, "min-width") == "0"
    assert page.property(name, "overflow-wrap") == "anywhere"
    assert page.property(name.parent, "column-gap", "gap") == "0.75rem"


@every_theme
def test_the_open_menu_moves_inside_the_screen(slug):
    page = Page(slug, "light", MENU.format(state="open"), width=PHONE)
    menu = page.soup.find(id="nav-links")

    # The script of the navigation measures the room.
    assert "var(--menu-room" in page.style(menu)["max-height"]
    assert page.property(menu, "overflow-y") == "auto"
    # Without this a control above comes back under the header that stays (2.4.11).
    assert page.property(menu.a, "scroll-margin-top") == "calc(-1 * 0px)"


@every_theme
def test_every_row_of_the_open_menu_is_as_wide_as_the_others(slug):
    page = Page(slug, "light", MENU_SAMPLE, width=PHONE)
    one = page.soup.select_one

    for name in (".site-nav__dropdown-toggle", ".site-nav__search-toggle", ".site-nav__lang-toggle",
                 ".site-nav__user .site-nav__cta", ".site-nav__search-form"):
        assert page.property(one(name), "width") == "100%", name
    # Here the button is in a box, and not beside it.
    assert page.property(one(".site-nav__user"), "display") == "block"
    for menu in page.soup.select(".site-nav ul"):
        assert page.property(menu, "position") == "static"
        assert page.property(menu, "background") == "transparent"
        for entry in menu.select("a"):
            assert page.property(entry, "padding") == "0.6rem 1rem"
            assert page.property(entry, "overflow-wrap") == "anywhere"
    # The name is beside its picture, and the arrow at the end of the row.
    for button in page.soup.select("[aria-expanded]"):
        assert page.property(button, "justify-content") is None
        assert page.property(one(".site-nav__dropdown-arrow"), "margin-inline-start") == "auto"


@every_theme
@pytest.mark.parametrize("width", (PHONE, 1280))
def test_the_arrow_of_a_submenu_is_big_enough_to_see(slug, width):
    """It was a sign of the font, about 3 px wide."""
    page = Page(slug, "light", MENU_SAMPLE, width=width)

    for arrow in page.soup.select(".site-nav__dropdown-arrow"):
        assert page.property(arrow, "width") == page.property(arrow, "height") == "0.55em"
        assert page.property(arrow, "border").startswith("solid")
        assert page.property(arrow, "border-width") == "0 2px 2px 0"


@every_theme
def test_the_wide_menu_stays_on_its_line(slug):
    """The name of a club gives room first, and the search opens below its button."""
    page = Page(slug, "light", MENU_SAMPLE, width=1024)
    one = page.soup.select_one

    name = one(".site-nav__logo")
    assert [page.property(name, key) for key in ("flex", "min-width", "max-width")] == [
        "1 1 0", "12.5rem", "max-content",
    ]
    assert page.property(one(".site-nav__user-name"), "text-overflow") == "ellipsis"
    assert page.property(one(".site-nav__search-form"), "position") == "absolute"
    for menu in page.soup.select(".site-nav__dropdown-menu"):
        assert page.property(menu, "position") == "absolute"
        assert "var(--header-height" in page.style(menu)["max-height"]
        assert page.property(menu, "overflow-y") == "auto"


def test_a_menu_near_the_edge_opens_towards_the_other_side():
    html = MENU_SAMPLE.replace("site-nav__dropdown open", "site-nav__dropdown open site-nav__dropdown--end", 1)
    page = Page("zen", "light", html, width=1024)
    menu = page.soup.select_one(".site-nav__dropdown-menu")

    assert (page.property(menu, "left"), page.property(menu, "right")) == ("auto", "0")
    assert "'site-nav__dropdown--end'" in NAVBAR.read_text()


def test_the_menu_is_a_list_of_links_behind_buttons():
    """Read in the source: the roles of a menu promise the arrow keys, and here Tab goes on."""
    source = NAVBAR.read_text()

    assert not re.search(r'role="(menu|menuitem|none)"|aria-haspopup', source)
    template = source.partition("<script>")[0]
    buttons = re.findall(r"<button[^>]*__(?:toggle|dropdown-toggle|lang-toggle|search-toggle)\b[^>]*>", template)
    assert len(buttons) == 5
    assert all('aria-expanded="false"' in button for button in buttons)


def test_escape_closes_one_thing_at_a_time():
    """Read in the source of the script: the test image has no JavaScript runtime."""
    script = NAVBAR.read_text()

    assert script.count("e.key !== 'Escape'") == script.count("'Escape'") == 1
    handler = script.partition("e.key !== 'Escape'")[2].partition("});")[0]
    assert "} else if (isOpen(navToggle)) {" in handler
    assert handler.rstrip().endswith("if (button) button.focus();")


def test_tab_goes_round_in_the_open_menu():
    """Read in the source of the script: the test image has no JavaScript runtime."""
    script = NAVBAR.read_text()
    trap = script.partition("e.key !== 'Tab'")

    # From the button of the menu too, that is outside the menu.
    assert trap[0].rstrip().endswith(
        "navToggle.parentElement.addEventListener('keydown', function(e) {\n        if ("
    )
    # The links of a closed submenu cannot have the focus: the last one is not there.
    assert "getClientRects().length" in trap[2].partition("var first")[0]


@every_theme
@pytest.mark.parametrize("name", ["slider", "banner"])
@pytest.mark.parametrize("width", [PHONE, 1280])
def test_a_hero_has_the_height_that_was_chosen(slug, name, width):
    def height(chosen):
        page = Page(slug, "light", HERO.format(name=name, height=chosen), width=width)
        return page.property(page.soup.section, "min-height")

    # A full screen is the part that the bars of the browser do not cover.
    for chosen, wanted in (("50vh", "50vh"), ("75vh", "75vh"), ("100vh", "100svh")):
        assert height(chosen) == wanted
    # "Auto" is the height of the theme.
    of_the_theme = Page(slug, "light", f'<html><body><section class="block-hero-{name}">', width=width)
    assert height("auto") == of_the_theme.property(of_the_theme.soup.section, "min-height")


@every_theme
@pytest.mark.parametrize("name", ["slider", "banner", "video"])
def test_the_text_of_a_hero_is_in_the_middle_of_its_height(slug, name):
    page = Page(slug, "light", HERO.format(name=name, height="auto"))
    [over] = page.soup.select(f".block-hero-{name}__overlay")
    [text] = page.soup.select(f".block-hero-{name}__content")

    assert page.property(over, "display") == "grid"
    assert page.property(over, "align-items") == "center"
    assert page.property(over, "align-self") == "stretch"
    # Tricolore has the text on the left, the others in the middle.
    sides = "0 auto" if slug == "tricolore" else "auto"
    assert page.property(text, "margin-inline") == sides


BOXES = """
<html><body><main>
  <div class="form-group form-check"><input type="checkbox"><label>Mitgliedschaftshinweise</label></div>
  <div class="form-group form-check"><input type="checkbox"><label>Veranstaltungen</label>
    <button class="field-help-btn">?</button><p class="form-help-text">Help</p></div>
  <div class="auth-card"><div class="form-group form-check">
    <input type="radio"><label class="address">vorstand@motorradfreunde.example.org</label></div></div>
</main></body></html>
"""


@every_theme
def test_a_long_word_of_a_checkbox_is_never_cut(slug):
    """It breaks where its language wants, and in Safari where the line ends."""
    page = Page(slug, "light", BOXES, width=PHONE)

    for label in page.soup.select("label"):
        assert page.property(label, "overflow-wrap") == "anywhere"
        # An address would get a hyphen that is not in it.
        hyphens = "manual" if "address" in label.get("class", []) else "auto"
        assert page.property(label, "hyphens") == hyphens
