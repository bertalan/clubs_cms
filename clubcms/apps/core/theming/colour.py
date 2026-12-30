"""Colours: what staff can type, WCAG 2.2 contrast, readable variants."""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from PIL import ImageColor

HEX = re.compile(r"#[0-9A-Fa-f]{6}")
TYPED = re.compile(r"#[0-9A-Fa-f]{3}|#[0-9A-Fa-f]{6}|[A-Za-z]{3,20}")

TEXT_MINIMUM = 4.5
TEXT_TARGET = 7
UI_MINIMUM = 3

WHITE = "#FFFFFF"
NEAR_BLACK = "#111111"
BLACK = "#000000"


def typed_colour(value) -> str | None:
    """
    A colour typed by staff in the form #RRGGBB, or None if it is not a colour.

    The fields ask for #RRGGBB. They also fit the short form and the names that
    browsers know, so a site may already have them.
    """
    if not isinstance(value, str) or not TYPED.fullmatch(value.strip()):
        return None
    value = value.strip()
    if HEX.fullmatch(value):
        return value
    try:
        return _to_hex(ImageColor.getrgb(value))
    except ValueError:
        return None


def check_typed_colours(instance, fields):
    """For the ``clean()`` of a model: refuse what is not a colour."""
    message = _("Enter the colour as a hex code like #0F172A.")
    wrong = {
        name: message
        for name in fields
        if getattr(instance, name) and not typed_colour(getattr(instance, name))
    }
    if wrong:
        raise ValidationError(wrong)


# ---------------------------------------------------------------------------
# Contrast
# ---------------------------------------------------------------------------


def luminance(colour: str) -> float:
    """Relative luminance of WCAG 2.2. Ignores the transparency."""
    red, green, blue = _linear(colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    dark, light = sorted((luminance(first), luminance(second)))
    return (light + 0.05) / (dark + 0.05)


def lowest_contrast(colour: str, backgrounds) -> float:
    return min(contrast(colour, background) for background in backgrounds)


# ---------------------------------------------------------------------------
# Derived colours. Lightness changes in OKLCH, so the hue stays the same.
# ---------------------------------------------------------------------------


def text_on(background: str) -> str:
    """White or almost black, the more readable one."""
    best = max((WHITE, NEAR_BLACK), key=lambda text: contrast(text, background))
    # On a few middle tones neither is enough, and only full black is.
    return best if contrast(best, background) >= TEXT_MINIMUM else BLACK


def readable(colour: str, backgrounds, minimum: float = TEXT_MINIMUM) -> str:
    """The colour, or the nearest lightness readable on all the backgrounds."""
    if lowest_contrast(colour, backgrounds) >= minimum:
        return colour
    lightness, a, b = _to_oklab(colour)
    for step in range(1, 101):
        for sign in (-1, 1):
            moved = lightness + sign * step / 100
            if 0 <= moved <= 1:
                candidate = _from_oklab(moved, a, b)
                if lowest_contrast(candidate, backgrounds) >= minimum:
                    return candidate
    return max((BLACK, WHITE), key=lambda text: lowest_contrast(text, backgrounds))


def shade(colour: str) -> str:
    """A little darker, or a little lighter when the colour is already dark."""
    lightness, a, b = _to_oklab(colour)
    return _from_oklab(lightness - 0.08 if lightness > 0.35 else lightness + 0.08, a, b)


def mix(colour: str, other: str, share: float) -> str:
    """The colour with a share of the other one, from 0 to 1."""
    return _to_hex(
        round(ours * (1 - share) + theirs * share)
        for ours, theirs in zip(_channels(colour), _channels(other), strict=True)
    )


# ---------------------------------------------------------------------------
# Conversions
# ---------------------------------------------------------------------------


def _channels(colour):
    return [int(colour[i : i + 2], 16) for i in (1, 3, 5)]


def _to_hex(channels):
    return "#" + "".join(f"{channel:02X}" for channel in channels)


def _linear(colour):
    return [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in (channel / 255 for channel in _channels(colour))
    ]


def _to_oklab(colour):
    r, g, b = _linear(colour)
    long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    medium = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    short = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
        1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
        0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short,
    )


def _from_oklab(lightness, a, b):
    """The nearest colour that a screen can show: less vivid, same hue."""
    for step in range(41):
        vivid = 1 - step / 40
        long = (lightness + (0.3963377774 * a + 0.2158037573 * b) * vivid) ** 3
        medium = (lightness - (0.1055613458 * a + 0.0638541728 * b) * vivid) ** 3
        short = (lightness - (0.0894841775 * a + 1.2914855480 * b) * vivid) ** 3
        linear = (
            4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
            -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
            -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
        )
        if all(-0.0005 <= value <= 1.0005 for value in linear):
            break
    return _to_hex(
        round(
            255
            * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)
        )
        for v in (min(max(value, 0), 1) for value in linear)
    )
