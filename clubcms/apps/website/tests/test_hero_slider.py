"""
The hero slider: what the page says before its script runs.

The script (``static/js/hero-slider.js``) shows the controls and moves the slides. How
it behaves needs a browser.
"""

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.utils import translation

from apps.website.blocks import HeroSliderBlock

CONTROLS = ".block-hero-slider__controls, .block-hero-slider__arrows"


def slider(slides=3, **values):
    block = HeroSliderBlock()
    slide = {"title": "Lake tour", "cta_text": "Read more", "cta_url": "https://example.com/"}
    html = block.render(block.to_python({"slides": [slide] * slides, **values}))
    return BeautifulSoup(html, "html.parser")


def test_only_the_first_slide_can_be_reached():
    first, *others = slider().select(".block-hero-slider__slide")

    assert "active" in first["class"]
    assert not first.has_attr("inert")
    assert len(others) == 2
    for slide in others:
        assert slide.has_attr("inert")
        assert "active" not in slide["class"]


def test_one_slide_has_nothing_to_move():
    page = slider(1)

    assert page.select_one(".block-hero-slider__title")
    assert not page.select("button")
    assert not page.select("script")
    assert not page.select(CONTROLS)


def test_without_the_script_nothing_that_needs_it_is_shown():
    controls = slider().select(CONTROLS)

    assert len(controls) == 2
    assert all(part.has_attr("hidden") for part in controls)


def test_the_script_is_a_file_that_runs_once_for_all_the_sliders():
    """A module runs once, also when each slider of the page asks for it."""
    [script] = slider().select("script")

    assert script["type"] == "module"
    assert script["src"].endswith("js/hero-slider.js")
    assert not script.get_text(strip=True)
    assert (settings.BASE_DIR / "static" / "js" / "hero-slider.js").is_file()


def test_the_dots_are_buttons_and_one_is_the_current():
    """Tabs would promise panels and arrow keys."""
    page = slider()
    first, *others = page.select(".block-hero-slider__dot")

    assert not page.select("[role=tab], [role=tablist]")
    assert first["aria-current"] == "true"
    assert not any(dot.has_attr("aria-current") for dot in others)
    assert [dot["aria-label"] for dot in (first, *others)] == [
        "Go to slide 1", "Go to slide 2", "Go to slide 3",
    ]


@pytest.mark.parametrize(
    "setting, control",
    [
        ("show_arrows", ".block-hero-slider__arrow"),
        ("show_dots", ".block-hero-slider__dot"),
        ("autoplay", ".block-hero-slider__pause"),
    ],
)
def test_the_editor_can_take_a_control_away(setting, control):
    assert slider(**{setting: True}).select(control)
    assert not slider(**{setting: False}).select(control)


@pytest.mark.parametrize("autoplay", [True, False])
def test_the_autoplay_of_the_panel_reaches_the_page(autoplay):
    section = slider(autoplay=autoplay).section

    assert section["data-autoplay"] == ("true" if autoplay else "false")


@pytest.mark.parametrize("height", ["auto", "50vh", "75vh", "100vh"])
def test_the_height_of_the_panel_reaches_the_page(height):
    assert slider(height=height).section["data-height"] == height


@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_the_time_of_a_slide_is_a_number_in_every_language(language, settings):
    settings.USE_THOUSAND_SEPARATOR = True
    with translation.override(language):
        assert slider(interval=12000).section["data-interval"] == "12000"


def test_the_pause_button_has_both_its_names():
    """The script changes the name with the state, and cannot translate."""
    button = slider(autoplay=True).select_one(".block-hero-slider__pause")

    assert button["aria-label"] == button["data-pause"] == "Pause the slides"
    assert button["data-play"] == "Play the slides"
    assert not button.get_text(strip=True)
