"""
The tokens of a theme: names, formats, references and derived values.

A token is a role, such as ``link`` or ``nav-bg``, and the theme gives its value.
The formats are the barrier against CSS injection. No format admits a semicolon,
a bracket, an angle bracket, a colon, a slash or a character outside ASCII.
"""

import re

from .colour import UI_MINIMUM, mix, readable, shade, text_on

STATES = ("success", "warning", "error", "info")
PAGE_BACKGROUNDS = ("bg", "surface", "surface-muted")

REQUIRED_COLOURS = (
    *PAGE_BACKGROUNDS,
    "text",
    "text-muted",
    "heading",
    "border",
    "brand",
    "on-brand",
    "action",
    "on-action",
    "action-hover",
    "link",
    "link-hover",
    "accent",
    "accent-text",
    "focus",
)
# Without a value these have none: the common stylesheet will bring its own.
OPTIONAL_COLOURS = (
    *(f"{state}-{part}" for state in STATES for part in ("bg", "fg", "border")),
    "hero-overlay",
)
DEFAULT_COLOURS = {
    "on-action-hover": "{on-action}",
    "action-edge": "{action}",
    "nav-bg": "{brand}",
    "nav-fg": "{on-brand}",
    "nav-fg-active": "{on-brand}",
    "nav-border": "{brand}",
    "footer-bg": "{brand}",
    "footer-fg": "{on-brand}",
    "footer-muted": "{on-brand}",
    "footer-link": "{on-brand}",
}
COLOURS = (*REQUIRED_COLOURS, *DEFAULT_COLOURS, *OPTIONAL_COLOURS)
TRANSPARENT_COLOURS = ("border", "nav-border", "hero-overlay")

# Formats. [0-9] and not \d, which also matches the digits of other scripts.
_COLOUR = r"#[0-9A-Fa-f]{6}"
_ALPHA = r"(?:[0-9A-Fa-f]{2})?"
_NUMBER = r"(?:[0-9]{0,4}\.)?[0-9]{1,4}"
_LENGTH = rf"(?:0|{_NUMBER}(?:px|rem|em|vh|svh|%))"
_OFFSET = rf"-?(?:0|{_NUMBER}(?:px|rem))"
_FONT = r"(?:'[A-Za-z0-9 -]+'|-?[A-Za-z][A-Za-z0-9-]*)"

COLOUR = re.compile(_COLOUR)
TRANSPARENT = re.compile(_COLOUR + _ALPHA)
LENGTH = re.compile(_LENGTH)
MOVE = re.compile("-?" + _LENGTH)
DURATION = re.compile(r"[0-9]{1,5}ms")
SHADOW = re.compile(rf"none|(?:inset )?{_OFFSET}(?: {_OFFSET}){{1,3}} {_COLOUR}{_ALPHA}")
FONTS = re.compile(rf"{_FONT}(?:, ?{_FONT})*")
CASE = re.compile(r"none|uppercase")

REQUIRED_SHARED = ("font-body", "font-heading")
SHARED = {
    "font-body": FONTS,
    "font-heading": FONTS,
    "heading-weight": re.compile(r"[1-9]00"),
    "heading-case": CASE,
    "heading-tracking": MOVE,
    "label-case": CASE,
    "radius-s": LENGTH,
    "radius-m": LENGTH,
    "radius-control": LENGTH,
    "radius-round": LENGTH,
    "border-width": LENGTH,
    "shadow-1": SHADOW,
    "shadow-2": SHADOW,
    "shadow-focus": SHADOW,
    "motion": DURATION,
    "hover-lift": MOVE,
    "section-pad": LENGTH,
    "content-max": LENGTH,
    "hero-height": LENGTH,
    "hero-image-opacity": re.compile(r"0(?:\.[0-9]{1,4})?|1"),
}
EXTRA_FORMATS = (TRANSPARENT, MOVE, DURATION, SHADOW)

# Text and the backgrounds that the pages put behind it.
TEXT_ON = {
    **dict.fromkeys(
        ("text", "text-muted", "heading", "link", "link-hover", "accent-text"),
        PAGE_BACKGROUNDS,
    ),
    "on-brand": ("brand",),
    "on-action": ("action",),
    "on-action-hover": ("action-hover",),
    **dict.fromkeys(("nav-fg", "nav-fg-active"), ("nav-bg",)),
    **dict.fromkeys(("footer-fg", "footer-muted", "footer-link"), ("footer-bg",)),
    **{f"{state}-fg": (f"{state}-bg",) for state in STATES},
}
# What a person must see without reading it. A main button is on the page or on a card.
UI_ON = {"focus": PAGE_BACKGROUNDS, "action-edge": ("bg", "surface")}

REFERENCE = re.compile(r"\{([a-z0-9-]+)\}")

# Every format above stays inside this set of characters.
SAFE_VALUE = re.compile(r"(?:[#A-Za-z0-9 .,%-]|'[A-Za-z0-9 -]*'){1,1000}")
SAFE_NAME = re.compile(r"--[a-z0-9-]{1,60}")


class TokenError(ValueError):
    def __init__(self, name, message):
        super().__init__(message)
        self.name = name


def is_valid(name: str, value: str) -> bool:
    if name in SHARED:
        return bool(SHARED[name].fullmatch(value))
    pattern = TRANSPARENT if name in TRANSPARENT_COLOURS else COLOUR
    return bool(pattern.fullmatch(value))


def fill(name: str, text: str, value_of) -> str:
    """Replace each ``{token}`` in the text with what ``value_of`` returns."""

    def replace(match):
        try:
            return value_of(match[1])
        except KeyError:
            raise TokenError(
                name, f'"{match[1]}" is not a token with a value'
            ) from None

    return REFERENCE.sub(replace, text)


def resolve(raw: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """
    The final values, and the errors by token.

    Each value is checked before another one can use it: this also stops the
    references that would grow without end.
    """
    values, errors = {}, {}

    def value_of(name, trail=()):
        if name in values:
            return values[name]
        if name in trail:
            raise TokenError(name, f"circular reference, {' > '.join((*trail, name))}")
        value = fill(name, raw[name], lambda other: value_of(other, (*trail, name)))
        if not is_valid(name, value):
            raise TokenError(name, f"invalid value {value[:60]!r}")
        values[name] = value
        return value

    for name in raw:
        try:
            value_of(name)
        except TokenError as error:
            errors[error.name] = str(error)
    return values, errors


def scheme_tokens(roles: dict[str, str], scheme: dict[str, str]) -> dict[str, str]:
    """
    The colours of the club by token.

    ``scheme`` has the fields of ``ColorScheme`` that hold a colour, and ``roles``
    says which one becomes brand, action and accent.
    """
    given = {
        "bg": scheme.get("surface"),
        "surface": scheme.get("surface_alt"),
        "text": scheme.get("text_primary"),
        "text-muted": scheme.get("text_muted"),
        **{role: scheme.get(field) for role, field in roles.items()},
    }
    return {name: colour for name, colour in given.items() if colour}


def with_scheme(raw: dict[str, str], roles: dict[str, str], scheme: dict[str, str]):
    """
    The final values with the colours of the club in place of those of the theme.

    The text on the brand, the actions and the accent of the club is chosen
    again. The other texts keep their hue and move only as much as they need to
    be readable: a theme never gets this correction on its own colours.
    """
    given = scheme_tokens(roles, scheme)
    raw = raw | given
    before, _ = resolve(raw)

    def is_fixed(name):
        return not REFERENCE.search(raw[name])

    # Variants of a colour that the club has replaced.
    if "bg" in given and is_fixed("surface-muted"):
        raw["surface-muted"] = mix(before["bg"], before["text"], 0.06)
    if "action" in given and is_fixed("action-hover"):
        raw["action-hover"] = shade(before["action"])
    if "action" in given:
        raw["action-edge"] = "{action}"
    if "accent" in given and is_fixed("accent-text"):
        raw["accent-text"] = before["accent"]

    before, _ = resolve(raw)
    for name in ("on-brand", "on-action", "on-action-hover"):
        (background,) = TEXT_ON[name]
        raw[name] = text_on(before[background])

    values, _ = resolve(raw)
    for name, backgrounds in TEXT_ON.items():
        chosen_by_the_club = name == "text" and name in given
        # The states do not depend on the scheme.
        if not chosen_by_the_club and name.removesuffix("-fg") not in STATES:
            values[name] = readable(values[name], [values[b] for b in backgrounds])
    for name, backgrounds in UI_ON.items():
        values[name] = readable(
            values[name], [values[b] for b in backgrounds], UI_MINIMUM
        )
    return values


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------


def css_name(token: str) -> str:
    if token in COLOURS and not token.startswith(("nav-", "footer-", "hero-")):
        return f"--color-{token}"
    return f"--{token}"


def css_variables(values: dict[str, str]) -> dict[str, str]:
    return {css_name(token): value for token, value in values.items()}


def checked_css(variables: dict[str, str]) -> dict[str, str]:
    """
    The same variables, if none of them can leave its place in a ``<style>`` tag.

    The last barrier: the values were already checked where they came from.
    """
    for name, value in variables.items():
        if not SAFE_NAME.fullmatch(name) or not SAFE_VALUE.fullmatch(value):
            raise ValueError(f"Not safe in a stylesheet: {name!r}")
    return variables
