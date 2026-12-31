"""The route of a ride: its type, its difficulty and its stops, in words that can be read."""

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.utils import translation

from apps.core.tests.css_page import declared
from apps.core.tests.test_theme_contrast import every_theme
from apps.website.blocks.route import RouteBlock

BLOCK = RouteBlock()
ICONS = Path(settings.BASE_DIR) / "static/vendor/fontawesome/css/all.min.css"


def choices(block, name):
    """Without the empty one."""
    return {key: str(label) for key, label in block.child_blocks[name].field.choices if key}


STOPS = choices(BLOCK.child_blocks["waypoints"].child_block, "icon_type")


def route(stops=("start", "end"), **values):
    waypoints = [
        {"name": f"Stop {number}", "coordinates": f"46.5,{number}", "icon_type": kind}
        for number, kind in enumerate(stops)
    ]
    html = BLOCK.render(BLOCK.to_python({"title": "Lake tour", "waypoints": waypoints, **values}))
    return BeautifulSoup(html, "html.parser")


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_type_and_the_difficulty_are_words_in_the_language_of_the_page(language):
    with translation.override(language):
        types, levels = choices(BLOCK, "route_type"), choices(BLOCK, "difficulty")
        for kind, label in types.items():
            assert route(route_type=kind).select_one(".block-route__meta").span.string == label
        for level, label in levels.items():
            [badge] = route(difficulty=level).select(".block-route__difficulty")
            assert badge["data-level"] == level
            assert badge.get_text(" ", strip=True).endswith(label)
    assert "Off-road / adventure" in types.values() or language != "en"


@every_theme
def test_each_difficulty_has_its_colour(slug):
    looks = [
        declared(f'.block-route__difficulty[data-level="{level}"]', slug)
        for level in choices(BLOCK, "difficulty")
    ]

    assert all(look.get("color") for look in looks)
    assert len({look["color"] for look in looks}) == len(looks)


def test_a_stop_shows_its_icon_and_what_it_means():
    """A plain waypoint has its number, and nothing else to say."""
    special = [kind for kind in STOPS if kind != "waypoint"]
    page = route([*special, "waypoint"])
    *stops, plain = page.select(".block-route__waypoint")
    names = ICONS.read_text()

    seen = set()
    for kind, stop in zip(special, stops, strict=True):
        [icon] = stop.select(".block-route__waypoint-type i")
        assert icon["aria-hidden"] == "true"
        assert f".{icon['class'][-1]}" in names
        assert STOPS[kind] in stop.get_text()
        seen.add(icon["class"][-1])
    assert len(seen) == len(special)
    assert not plain.select("i")


def test_the_map_has_the_same_icons():
    page = route(["start", "fuel", "waypoint", "end"])
    points = json.loads(page.select_one("[data-map]")["data-map"])["points"]

    icons = [point.get("icon") for point in points]
    in_the_list = [icon["class"][-1] for icon in page.select(".block-route__waypoint-type i")]
    assert [icon for icon in icons if icon] == in_the_list
    assert icons[2] is None
    assert points[1]["lines"][0] == "Fuel stop"
