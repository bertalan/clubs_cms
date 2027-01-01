"""A banner shows what the editor chooses: where the text is, and what is over the photo."""

import pytest
from bs4 import BeautifulSoup

from apps.core.theming.colour import TEXT_MINIMUM, contrast
from apps.website.blocks import HeroBannerBlock

from .css_page import Page, over, parse, to_hex
from .test_theme_blocks import own_schemes
from .test_theme_contrast import club, every_mode, every_state, every_theme, name_of

PHOTOS = ("#FFFFFF", "#000000")

BANNER = """
<html><body><main>
  <section class="block-hero-banner" data-overlay="{overlay}" data-text-position="{place}">
    <img src="photo.jpg">
    <div class="block-hero-banner__overlay"><div class="container"><div class="block-hero-banner__content">
      <h2 class="block-hero-banner__title">Come along</h2>
      <p class="block-hero-banner__subtitle">Every Sunday</p>
      <div class="block-hero-banner__actions">
        <a href="#" class="btn btn-outline-light">Photos</a>
      </div>
    </div></div></div>
  </section>
</main></body></html>
"""


@every_theme
@pytest.mark.parametrize(
    "place, margin, side, row",
    [
        ("center", "auto", "center", "center"),
        ("left", "0 auto", "left", "flex-start"),
        ("right", "auto 0", "right", "flex-end"),
        ("bottom-left", "0 auto", "left", "flex-start"),
        ("bottom-right", "auto 0", "right", "flex-end"),
    ],
)
def test_the_text_of_a_banner_is_where_the_editor_wants_it(slug, place, margin, side, row):
    page = Page(slug, "light", BANNER.format(overlay="dark", place=place))
    [layer] = page.soup.select(".block-hero-banner__overlay")
    [text] = page.soup.select(".block-hero-banner__content")
    [subtitle] = page.soup.select(".block-hero-banner__subtitle")
    [actions] = page.soup.select(".block-hero-banner__actions")

    assert page.property(layer, "align-items") == ("end" if "bottom" in place else "center")
    assert page.property(text, "margin-inline") == margin
    assert page.property(subtitle, "margin-inline") == margin
    assert page.property(text, "text-align") == side
    assert page.property(actions, "justify-content") == row


@pytest.mark.parametrize("slug", ["terra", "zen"])
def test_a_text_at_the_bottom_is_not_cut(slug):
    """Terra has a slope at the bottom of its banners, Zen a shadow under the text."""
    page = Page(slug, "light", BANNER.format(overlay="dark", place="bottom-right"))
    [layer] = page.soup.select(".block-hero-banner__overlay")

    assert page.property(layer, "padding-bottom") == {"terra": "80px", "zen": "2.5rem"}[slug]


def section_of(**values):
    block = HeroBannerBlock()
    html = block.render(block.to_python({"title": "Come along", **values}))
    return BeautifulSoup(html, "html.parser").section


def test_what_the_editor_chooses_reaches_the_page():
    section = section_of(height="50vh", overlay="light", text_position="bottom-left")

    assert section["data-height"] == "50vh"
    assert section["data-overlay"] == "light"
    assert section["data-text-position"] == "bottom-left"
    # A banner saved without a choice has what the panel proposes.
    assert section_of()["data-height"] == "75vh"


def on_the_photo(page, photo):
    """What is behind the text: the photo, the layer over it, and the box of the text."""
    behind = [parse(photo)]
    for holder in page.soup.select(".block-hero-banner__overlay, .block-hero-banner__content"):
        behind = [over(one, back) for one in page.fills(holder) for back in behind] or behind
    return behind


@every_theme
@every_mode
@every_state
@pytest.mark.parametrize("overlay", ["none", "light", "gradient"])
def test_the_text_of_a_banner_is_readable_on_any_photo(slug, mode, state, overlay):
    for own in own_schemes(mode):
        variables = own and club(slug, mode, own)
        page = Page(slug, mode, BANNER.format(overlay=overlay, place="center"), state, club=variables)

        assert page.property(page.soup.img, "opacity") == "1"
        for photo in PHOTOS:
            for behind in on_the_photo(page, photo):
                for element in page.soup.select("h2, p, a"):
                    fills = page.fills(element) or [(0, 0, 0, 0)]
                    back = over(fills[0], behind)
                    text = to_hex(over(page.texts(element)[0], back))
                    assert contrast(text, to_hex(back)) >= TEXT_MINIMUM, name_of(element)


@every_theme
def test_each_layer_over_the_photo_of_a_banner_is_different(slug):
    seen = []
    for overlay in ("none", "light", "dark", "gradient"):
        page = Page(slug, "light", BANNER.format(overlay=overlay, place="center"))
        [layer] = page.soup.select(".block-hero-banner__overlay")
        seen.append((page.property(layer, "background"), page.property(page.soup.img, "opacity")))

    assert seen[0] == ("none", "1")
    assert len({*seen}) == 4
