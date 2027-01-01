"""Colours and tokens: what they accept, what they derive, what reaches the CSS."""

import pytest

from apps.core.theming import tokens
from apps.core.theming.colour import (
    contrast,
    lowest_contrast,
    readable,
    text_on,
    typed_colour,
)
from apps.core.theming.contract import SAMPLE_SCHEMES
from apps.core.theming.manifest import load
from apps.core.theming.resolver import STARTER

HOSTILE = [
    "</style><script>alert(1)</script>",
    "#111111;}body{display:none",
    "#111111}",
    "#111111/*",
    "url(https://example.com/x)",
    "url(//example.com)",
    "expression(alert(1))",
    "var(--color-text)",
    '#111111" onload="x',
    "#111111\n",
    "#111111\n--color-text:red",
    "\\3c/style",
    "javascript:alert(1)",
    "@import 'x'",
    "#１１１１１１",
    "#111111é",
    "<!--",
    "&lt;",
    "'",
    "",
]


# -- Colours --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("#0F172A", "#0F172A"),
        ("#0f172a", "#0f172a"),
        (" #0F172A ", "#0F172A"),
        ("#abc", "#AABBCC"),
        ("red", "#FF0000"),
        ("Navy", "#000080"),
        ("0F172A", None),
        ("#12", None),
        ("#12345", None),
        ("rgb(1,2,3)", None),
        ("nocolour", None),
        (None, None),
        (5, None),
    ],
)
def test_colours_typed_by_staff(value, expected):
    assert typed_colour(value) == expected


@pytest.mark.parametrize("value", HOSTILE)
def test_hostile_text_is_never_a_colour(value):
    assert typed_colour(value) in (None, "#111111")


@pytest.mark.parametrize(
    ("first", "second", "ratio"),
    [
        ("#000000", "#FFFFFF", 21),
        ("#FFFFFF", "#000000", 21),
        ("#777777", "#FFFFFF", 4.48),
        ("#767676", "#FFFFFF", 4.54),
        ("#0000FF", "#FFFFFF", 8.59),
    ],
)
def test_contrast_of_wcag(first, second, ratio):
    assert contrast(first, second) == pytest.approx(ratio, abs=0.005)


def test_text_on_any_grey_is_readable():
    for level in range(256):
        grey = f"#{level:02X}{level:02X}{level:02X}"
        assert contrast(text_on(grey), grey) >= 4.5, grey


def test_a_readable_colour_does_not_change():
    assert readable("#8B1538", ["#FFFFFF"]) == "#8B1538"


@pytest.mark.parametrize("colour", ["#F59E0B", "#D4AF37", "#F2C94C", "#FF3366"])
def test_a_corrected_colour_is_readable_and_keeps_its_tint(colour):
    backgrounds = ["#FFFFFF", "#F5F1E6"]
    corrected = readable(colour, backgrounds)

    assert lowest_contrast(corrected, backgrounds) >= 4.5
    order = sorted((1, 3, 5), key=lambda i: int(colour[i : i + 2], 16))
    assert order == sorted((1, 3, 5), key=lambda i: int(corrected[i : i + 2], 16))


def test_with_no_readable_colour_the_best_one_is_black_or_white():
    assert readable("#F59E0B", ["#000000", "#777777", "#FFFFFF"]) in ("#000000", "#FFFFFF")


# -- Tokens ---------------------------------------------------------------------


def raw(**changes):
    values = dict(load(STARTER).tokens["light"])
    values.update({name.replace("_", "-"): value for name, value in changes.items()})
    return values


@pytest.mark.parametrize("value", HOSTILE)
@pytest.mark.parametrize("name", [*tokens.SHARED, "bg", "border", "nav-bg"])
def test_no_token_accepts_hostile_text(name, value):
    assert not tokens.is_valid(name, value)


@pytest.mark.parametrize(
    ("name", "good", "bad"),
    [
        ("bg", "#F7F7F5", "#F7F7F580"),
        ("border", "#F7F7F580", "#F7F7F58"),
        ("radius-s", "4px", "4"),
        ("radius-s", "0", "-4px"),
        ("hover-lift", "-3px", "--3px"),
        ("heading-weight", "700", "bold"),
        ("motion", "200ms", "0.2s"),
        ("shadow-1", "4px 4px 0 #0A0A0A", "4px 4px 0 black"),
        ("shadow-1", "inset 0 -1px 2px #0A0A0A33", "0 0 0 0 0 #0A0A0A"),
        ("font-body", "'Playfair Display', Georgia, serif", "'Playfair, serif"),
        ("font-body", "system-ui, -apple-system", '"Inter", serif'),
        ("hero-image-opacity", "0.6", "1.5"),
    ],
)
def test_formats(name, good, bad):
    assert tokens.is_valid(name, good)
    assert not tokens.is_valid(name, bad)


def test_references_are_followed():
    values, errors = tokens.resolve(raw(shadow_1="4px 4px 0 {border}", border="{text}"))

    assert not errors
    assert values["heading"] == "#1A1A1A"
    assert values["shadow-1"] == "4px 4px 0 #1A1A1A"
    assert values["nav-bg"] == values["brand"]


def test_a_circular_reference_is_an_error():
    _, errors = tokens.resolve(raw(link="{accent-text}", accent_text="{link}"))

    assert "circular reference, link > accent-text > link" in errors["link"]


def test_an_unknown_reference_is_an_error():
    _, errors = tokens.resolve(raw(link="{lnk}"))

    assert errors == {"link": '"lnk" is not a token with a value'}


def test_references_cannot_grow_without_end():
    names = list(tokens.SHARED)
    bomb = {name: f"{{{after}}}" * 9 for name, after in zip(names, names[1:])}
    bomb[names[-1]] = "1"

    values, errors = tokens.resolve(bomb)

    assert values == {names[-1]: "1"}
    assert errors


# -- Colours of a club ----------------------------------------------------------

LIGHT = SAMPLE_SCHEMES["racing red"][1]


def test_the_club_colours_go_to_the_roles_of_the_theme():
    roles = {"brand": "primary", "action": "primary", "accent": "secondary"}
    values = tokens.with_scheme(raw(), roles, LIGHT)

    assert values["bg"] == LIGHT["surface"]
    assert values["surface"] == LIGHT["surface_alt"]
    assert values["text"] == LIGHT["text_primary"]
    assert values["brand"] == values["action"] == values["nav-bg"] == LIGHT["primary"]
    assert values["accent"] == LIGHT["secondary"]


def test_a_field_without_colour_keeps_the_one_of_the_theme():
    values = tokens.with_scheme(raw(), {"brand": "primary"}, {"surface": "#FFFFFF"})

    assert values["bg"] == "#FFFFFF"
    assert values["brand"] == raw()["brand"]


@pytest.mark.parametrize("name", SAMPLE_SCHEMES)
def test_with_the_club_colours_everything_stays_readable(name):
    roles = {"brand": "primary", "action": "secondary", "accent": "accent"}
    values = tokens.with_scheme(raw(), roles, SAMPLE_SCHEMES[name][1])

    for token, backgrounds in tokens.TEXT_ON.items():
        if token in values:
            ratio = lowest_contrast(values[token], [values[b] for b in backgrounds])
            assert ratio >= 4.5, token
    for token in ("focus", "action-edge"):
        assert lowest_contrast(values[token], [values["bg"], values["surface"]]) >= 3, token


def test_the_edge_of_a_button_is_its_fill_where_that_is_easy_to_see():
    roles = {"brand": "primary", "action": "primary"}
    own = raw(**{"action_edge": "#C7800C"})

    assert tokens.resolve(raw())[0]["action-edge"] == tokens.resolve(raw())[0]["action"]
    # A club with its own colour for the buttons does not keep the edge of the theme.
    assert tokens.with_scheme(own, roles, LIGHT)["action-edge"] == LIGHT["primary"]
    assert tokens.with_scheme(own, {}, {"surface": "#FFFFFF"})["action-edge"] == "#C7800C"


# -- CSS ------------------------------------------------------------------------


def test_names_of_the_css_variables():
    names = tokens.css_variables({"bg": "#FFFFFF", "nav-bg": "#FFFFFF", "motion": "1ms"})

    assert list(names) == ["--color-bg", "--nav-bg", "--motion"]


def test_every_value_of_a_theme_passes_the_last_barrier():
    variables = tokens.css_variables(load(STARTER).values("light"))

    assert tokens.checked_css(variables) == variables


@pytest.mark.parametrize("value", HOSTILE)
def test_the_last_barrier_stops_hostile_text(value):
    with pytest.raises(ValueError):
        tokens.checked_css({"--color-bg": value})
    with pytest.raises(ValueError):
        tokens.checked_css({f"--{value}": "#FFFFFF"})
