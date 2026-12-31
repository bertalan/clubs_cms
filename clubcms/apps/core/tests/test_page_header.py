"""
The header covers nothing, whatever the name of the club and the language are.

This reads the rules of the stylesheets. How tall a header is needs a browser.
"""

import re
from pathlib import Path

from django.conf import settings

from .css_page import Page
from .test_theme_contrast import every_theme

TEMPLATES = Path(settings.BASE_DIR) / "templates"
# The class of a page is on its body, and often on the section inside too.
PAGE_CLASSES = sorted(
    {
        name
        for template in TEMPLATES.rglob("*.html")
        for names in re.findall(r"{% block body_class %}([^{]+){%", template.read_text())
        for name in names.split()
    }
)
PAGE = """
<html><body class="{name}">
  <header><nav class="site-nav"><div class="container"><a href="#">News</a></div></nav></header>
  <main><section class="{name}"><div class="container"><a href="#">More</a></div></section></main>
</body></html>
"""


@every_theme
def test_the_header_takes_its_own_room(slug):
    """A fixed one needs a space as tall as itself, and nobody knows how tall."""
    page = Page(slug, "light", PAGE.format(name="page-home"))

    for part in (page.soup.header, page.soup.nav):
        assert page.property(part, "position") != "fixed"


@every_theme
def test_the_focus_does_not_go_under_a_header_that_stays(slug):
    """Going back with the keyboard, the page stops below the header (2.4.11)."""
    page = Page(slug, "light", PAGE.format(name="page-home"))
    stays = page.property(page.soup.header, "position") == "sticky"

    assert stays == (slug in ("velocity", "clubs"))
    room = page.property(page.soup.html, "scroll-padding-top")
    assert room == ("calc(8rem + 1rem)" if stays else "0px")
    assert page.property(page.soup.header.a, "scroll-margin-top") == f"calc(-1 * {room})"


@every_theme
def test_the_space_of_a_page_is_not_above_its_header(slug):
    page = Page(slug, "light", PAGE.format(name=" ".join(PAGE_CLASSES)))

    assert "page-about" in PAGE_CLASSES
    assert page.property(page.soup.body, "padding") == "0"
    assert page.property(page.soup.section, "padding") != "0"


@every_theme
def test_a_narrow_page_does_not_make_the_header_narrow(slug):
    """The menu would go on more lines."""
    page = Page(slug, "light", PAGE.format(name="page-payment"))
    header, section = page.soup.select(".container")

    assert page.property(header, "max-width") == "1200px"
    assert page.property(section, "max-width") == "640px"


MENU = """
<html><body><header><nav class="site-nav"><div class="container"><div class="site-nav__links">
  <a href="#">News</a>
  <div class="site-nav__dropdown"><button class="site-nav__dropdown-toggle">About</button></div>
  <div class="site-nav__user"><div class="site-nav__dropdown">
    <button class="site-nav__dropdown-toggle site-nav__user-toggle">Mario</button>
  </div></div>
</div></div></nav></header><main></main></body></html>
"""
TYPE = ("font-family", "font-size", "font-weight", "letter-spacing", "text-transform")


@every_theme
def test_a_menu_entry_looks_the_same_as_a_link_or_as_a_button(slug):
    page = Page(slug, "light", MENU)
    link = page.soup.select_one("a")

    for button in page.soup.select("button"):
        for name in TYPE:
            assert page.property(button, name) == page.property(link, name), name
