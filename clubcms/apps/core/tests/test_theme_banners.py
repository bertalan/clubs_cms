"""A banner shows what the editor chooses: where the text is, and what is over the photo."""

import json
from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.conf import settings
from django.db import connection
from django.db.migrations import RunPython
from wagtail.models import Page as SitePage

from apps.core.theming.colour import TEXT_MINIMUM, contrast
from apps.core.theming.manifest import load
from apps.website.blocks import HeroBannerBlock, HeroSliderBlock
from apps.website.models import HomePage

from .css_page import Page, _read, declared, over, parse, split, to_hex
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
    assert section_of()["data-height"] == "auto"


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


@every_theme
@pytest.mark.parametrize("width", [360, 1280])
def test_a_theme_has_one_height_and_its_manifest_says_it(slug, width):
    html = (
        f"<html><body>{section_of()}"
        '<section class="block-hero-slider" data-height="auto"></section>'
        '<section class="block-hero-video"></section>'
        '<section class="block-hero-banner page-home__hero"></section></body></html>'
    )
    page = Page(slug, "light", html, width=width)

    heights = {page.property(section, "min-height") for section in page.soup("section")}

    # The stylesheet of Clubs has its own for a phone.
    on_a_phone = {"clubs": "85vh"} if width == 360 else {}
    theme = load(settings.BASE_DIR / "themes" / slug)
    wanted = theme.tokens[theme.modes[0]]["hero-height"]
    # Never more than what the bars of the browser leave in sight.
    assert heights == {f"min({on_a_phone.get(slug, wanted)}, 100svh)"}


@every_theme
def test_a_browser_that_is_not_recent_has_the_height_of_the_theme(slug):
    plain = [
        declarations["min-height"]
        for prelude, declarations in _read("base.css")
        if ".block-hero-banner" in split(prelude) and "min-height" in declarations
    ]

    assert plain[0] == "var(--hero-height)"
    assert "--hero-height" in declared(":root", slug)


@pytest.mark.parametrize("width", [360, 1280])
def test_a_full_screen_says_that_the_page_goes_on(width):
    """
    In Velocity the header pushes the end of the banner out of the screen. The arrow is
    above that part, and the text is above the arrow.
    """
    html = (
        '<html><body><section class="block-hero-banner page-home__hero">'
        '<div class="block-hero-banner__overlay"><div class="page-home__hero-inner"></div></div>'
        '<div class="block-hero-banner__scroll-indicator"><svg></svg></div>'
        "</section></body></html>"
    )
    page = Page("velocity", "light", html, width=width, club={"--header-height": "91px"})
    [inner] = page.soup.select(".page-home__hero-inner")
    [arrow] = page.soup.select(".block-hero-banner__scroll-indicator")

    assert page.property(arrow, "position") == "absolute"
    assert page.property(arrow, "bottom") == "calc(91px + 1rem)"
    assert page.property(arrow, "height") == "2.25rem"
    assert page.property(inner, "padding-bottom") == "calc(calc(91px + 1rem) + 3rem)"


@pytest.mark.parametrize("block", [HeroBannerBlock(), HeroSliderBlock()], ids=["banner", "slider"])
def test_who_makes_a_banner_finds_the_height_of_the_theme(block):
    height = block.child_blocks["height"]

    assert height.get_default() == "auto"
    assert dict(height.field.choices)["auto"] == "Height of the theme"


@pytest.mark.django_db
def test_the_banners_of_before_keep_their_height():
    """
    Also one saved without a height, which had the default of then, on the page and in its
    last revision.
    """
    home = HomePage(title="Home", slug="banners")
    home.body = json.dumps([
        {"type": "hero_banner", "value": {"title": "No height"}},
        {"type": "hero_banner", "value": {"title": "Chosen", "height": "50vh"}},
        {"type": "hero_slider", "value": {"slides": []}},
        {"type": "rich_text", "value": "<p>Text</p>"},
    ])
    SitePage.objects.get(depth=1).add_child(instance=home)
    home.save_revision()

    migration = import_module("apps.website.migrations.0077_banners_as_high_as_the_theme")
    with connection.schema_editor() as editor:
        for operation in migration.Migration.operations:
            if isinstance(operation, RunPython):
                operation.code(apps, editor)

    def heights(body):
        return [block["value"].get("height") for block in body if block["type"] != "rich_text"]

    home = HomePage.objects.get(pk=home.pk)
    assert heights(home.body.raw_data) == ["75vh", "50vh", "75vh"]
    assert heights(json.loads(home.latest_revision.content["body"])) == ["75vh", "50vh", "75vh"]
    assert home.body.raw_data[3]["value"] == "<p>Text</p>"
