"""The reference in themes/README.md lists what the code accepts, and nothing else."""

import re

import pytest
from django.conf import settings

from apps.core.theming import manifest, tokens

TICKED = re.compile(r"`([^`]+)`")


def rows(heading):
    """The table under a heading: names of the first column, text of the second."""
    text = (settings.THEME_DIRS[0] / "README.md").read_text(encoding="utf-8")
    section = text.split(f"\n## {heading}\n")[1].split("\n## ")[0]
    for line in section.splitlines():
        if line.startswith("| `"):
            first, second = line.strip("| ").split(" | ")
            yield TICKED.findall(first), second


def names(heading):
    return [name for found, _ in rows(heading) for name in found]


@pytest.mark.parametrize(
    "heading, known",
    [
        ("Sections", manifest.TOP_LEVEL),
        ("Required colours", tokens.REQUIRED_COLOURS),
        ("Colours with a default", tokens.DEFAULT_COLOURS),
        ("Optional colours", tokens.OPTIONAL_COLOURS),
        ("Fonts, sizes and shadows", tokens.SHARED),
        ("Variants", manifest.VARIANTS),
        ("Slots", manifest.SLOTS),
        ("Files", manifest.FILES),
    ],
)
def test_the_reference_has_every_name(heading, known):
    assert names(heading) == list(known)


def test_the_reference_has_the_values_of_the_variants():
    documented = {
        name: tuple(TICKED.findall(values)) for (name,), values in rows("Variants")
    }
    assert documented == manifest.VARIANTS


def test_the_reference_has_the_defaults():
    documented = {
        name: TICKED.findall(value)[0]
        for (name,), value in rows("Colours with a default")
    }
    assert documented == tokens.DEFAULT_COLOURS


def test_the_examples_are_valid():
    for (name,), example in rows("Fonts, sizes and shadows"):
        assert tokens.is_valid(name, example.strip("`")), name


def test_the_reference_says_which_colours_can_be_transparent():
    text = (settings.THEME_DIRS[0] / "README.md").read_text(encoding="utf-8")
    found = [
        TICKED.findall(line)[0]
        for line in text.splitlines()
        if "can be transparent" in line
    ]
    assert sorted(found) == sorted(tokens.TRANSPARENT_COLOURS)
