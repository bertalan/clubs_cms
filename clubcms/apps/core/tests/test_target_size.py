"""
The small controls are easy to hit with a finger (WCAG 2.2, 2.5.8).

A target is at least 24 by 24 pixels, and does not lie on the one next to it. The
sizes come from the real stylesheets, without a browser.
"""

import re

from .css_page import Page, declared
from .test_theme_contrast import SLIDER_SAMPLE, every_theme

SMALLEST_TARGET = 24
NEWSLETTER = """
<html><body><main>
  <p class="page-newsletter__links"><a href="#">Leave</a> &middot; <a href="#">Archive</a></p>
</main></body></html>
"""


def pixels(value):
    number, unit = re.fullmatch(r"([\d.]+)(px|rem)", value).groups()
    return float(number) * (16 if unit == "rem" else 1)


@every_theme
def test_the_dots_of_the_slider_have_a_target_around_them(slug):
    """The dot stays small: what takes the click is a box with nothing in it."""
    page = Page(slug, "light", SLIDER_SAMPLE)
    target = declared(".block-hero-slider__dot::after", slug)

    assert target["content"] in ("''", '""')
    assert target["position"] == "absolute"
    for side in ("min-width", "min-height"):
        assert pixels(target[side]) >= SMALLEST_TARGET
    for dot in page.soup.select(".block-hero-slider__dot"):
        assert page.property(dot, "position") == "relative"


@every_theme
def test_the_other_buttons_of_the_slider_are_large_enough(slug):
    page = Page(slug, "light", SLIDER_SAMPLE)

    for button in page.soup.select(".block-hero-slider__pause, .block-hero-slider__arrow"):
        for side in ("width", "height"):
            assert pixels(page.property(button, side)) >= SMALLEST_TARGET


@every_theme
def test_the_targets_of_two_dots_do_not_overlap(slug):
    """From the centre of a dot to the next, on its line and on the one below."""
    page = Page(slug, "light", SLIDER_SAMPLE)
    row = page.soup.select_one(".block-hero-slider__dots")
    gap = pixels(page.property(row, "gap"))

    for dot in page.soup.select(".block-hero-slider__dot"):
        for side in ("width", "height"):
            assert pixels(page.property(dot, side)) + gap >= SMALLEST_TARGET, side


@every_theme
def test_many_dots_go_on_more_lines(slug):
    """On one line they would get narrower, or leave the screen of a phone."""
    page = Page(slug, "light", SLIDER_SAMPLE)
    row = page.soup.select_one(".block-hero-slider__dots")

    assert page.property(row, "flex-wrap") == "wrap"


@every_theme
def test_only_the_buttons_of_the_slider_take_the_clicks(slug):
    """The boxes they are in lie on the text of the slide."""
    page = Page(slug, "light", SLIDER_SAMPLE)

    for part in ("controls", "dots", "arrows"):
        box = page.soup.select_one(f".block-hero-slider__{part}")
        assert page.property(box, "pointer-events") == "none"
    for button in page.soup.select("button"):
        assert page.property(button, "pointer-events") == "auto"


@every_theme
def test_the_links_under_the_newsletter_form_do_not_touch(slug):
    """On a phone the second one goes on the line below."""
    page = Page(slug, "light", NEWSLETTER)

    for link in page.soup.select("a"):
        assert page.property(link, "display") == "inline-block"
        assert pixels(page.property(link, "line-height")) >= SMALLEST_TARGET


@every_theme
def test_the_help_button_of_a_field_is_large_enough(slug):
    html = "<html><body><button class=field-help-btn>?</button></body></html>"
    page = Page(slug, "light", html)

    for side in ("width", "height"):
        assert pixels(page.property(page.soup.button, side)) >= SMALLEST_TARGET
