"""
The colours of a small page, read from the real stylesheets without a browser.

It knows the part of CSS that decides a colour: the cascade, custom properties,
``color-mix``, transparent layers and gradients. It ignores images, positions and
the pseudo-elements, so a real page still needs a look in a browser.
"""

import re
from functools import cache, cached_property
from pathlib import Path

import soupsieve
from bs4 import BeautifulSoup
from django.conf import settings

from apps.core.theming.automatic import DARK, LIGHT, follow_device
from apps.core.theming.colour import contrast

CSS = Path(settings.BASE_DIR) / "static" / "css"
SCREEN_WIDTH = 1280
STATES = ("hover", "focus")
# The conditions of the stylesheets that the page meets, whatever its width.
TRUE = (
    "@media (hover: hover)",
    "@supports (hyphenate-limit-chars: 15 5 5)",
    "@supports (height: 100svh)",
)

PIECE = re.compile(r""""[^"]*"|'[^']*'|[{};]|[^{};"']+""")
# Up to two pairs of parentheses inside the fallback of a variable.
VARIABLE = re.compile(
    r"var\((--[\w-]+)\s*(?:,((?:[^()]|\((?:[^()]|\([^()]*\))*\))*))?\)"
)
NAMES = {
    "white": "#FFFFFF",
    "black": "#000000",
    "blue": "#0000FF",
    "transparent": "#00000000",
}
WHITE = (255, 255, 255, 1)
BLACK = (0, 0, 0, 1)


# -- Stylesheets ------------------------------------------------------------------


def _blocks(pieces):
    """Nested ``(prelude, content)``. A declaration has no content."""
    found, text = [], ""
    for piece in pieces:
        if piece == "{":
            found.append((" ".join(text.split()), _blocks(pieces)))
            text = ""
        elif piece in ("}", ";"):
            if text.strip():
                found.append((text.strip(), None))
            text = ""
            if piece == "}":
                break
        else:
            text += piece
    return found


def _on_a_screen(prelude, width):
    asked = re.fullmatch(r"@media (\(m\w+-width: \d+px\)(?: and |$))+", prelude)
    if not asked:
        return prelude in TRUE
    limits = re.findall(r"(min|max)-width: (\d+)px", prelude)
    return all(
        width >= int(limit) if side == "min" else width <= int(limit)
        for side, limit in limits
    )


def _style_rules(blocks, device, width):
    asked = {"dark": f"@media {DARK}", "light": f"@media {LIGHT}"}
    for prelude, content in blocks:
        if content is None:
            continue
        if not prelude.startswith("@"):
            pairs = (text.partition(":") for text, nested in content if nested is None)
            yield prelude, {name.strip(): value.strip() for name, _, value in pairs}
        elif _on_a_screen(prelude, width) or prelude == asked.get(device):
            yield from _style_rules(content, device, width)


def split(text):
    """At the commas that are outside the parentheses."""
    return [part.strip() for part in re.split(r",(?![^()]*(?:\([^()]*\)[^()]*)*\))", text)]


def _specificity(selector):
    selector = re.sub(r":where\([^)]*\)", "", selector)
    selector = re.sub(r":(?:not|is|has)\(", " ", selector)
    selector = re.sub(r"(:nth-[\w-]+)\([^)]*\)", r"\1", selector)
    ids = re.findall(r"#[\w-]+", selector)
    selector = re.sub(r"#[\w-]+", "", selector)
    classes = re.findall(r"\.[\w-]+|\[[^\]]*\]|:[\w-]+", selector)
    selector = re.sub(r"\.[\w-]+|\[[^\]]*\]|:[\w-]+|[()]", " ", selector)
    return len(ids), len(classes), len(re.findall(r"[a-z][\w-]*", selector))


@cache
def _read(sheet, device=None, width=SCREEN_WIDTH):
    """With a device, what the automatic version of the stylesheet says to it."""
    text = (CSS / sheet).read_text()
    if device:
        text = follow_device(text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return list(_style_rules(_blocks(iter(PIECE.findall(text))), device, width))


def declared(selector, theme, width=SCREEN_WIDTH):
    """What the rules with exactly this selector say. For the pseudo-elements."""
    found = {}
    for sheet in ("base.css", f"themes/{theme}/main.css"):
        for prelude, declarations in _read(sheet, width=width):
            if selector in split(prelude):
                found |= declarations
    return found


@cache
def rules(*sheets, device=None, width=SCREEN_WIDTH):
    """``(order, selector, declarations)``, from the weakest to the strongest."""
    found = []
    for sheet in sheets:
        for prelude, declarations in _read(sheet, device, width):
            for selector in split(prelude):
                if "::" in selector or ":focus-within" in selector:
                    continue
                selector = selector.replace(":hover", "[data-hover]")
                selector = re.sub(r":focus(-visible)?\b", "[data-focus]", selector)
                try:
                    compiled = soupsieve.compile(selector)
                except soupsieve.SelectorSyntaxError:
                    continue
                order = (*_specificity(selector), len(found))
                found.append((order, compiled, declarations))
    return sorted(found, key=lambda rule: rule[0])


# -- Colours ----------------------------------------------------------------------


def over(colour, background):
    """A colour that may be transparent, on one that is not."""
    alpha = colour[3]
    return (
        *(colour[i] * alpha + background[i] * (1 - alpha) for i in range(3)),
        1,
    )


def to_hex(colour):
    return "#" + "".join(f"{round(channel):02X}" for channel in colour[:3])


def ratio(first, second):
    return contrast(to_hex(first), to_hex(second))


def parse(text):
    """One colour as red, green, blue and alpha, or None."""
    text = NAMES.get(text.lower(), text)
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", text):
        text = "#" + "".join(2 * digit for digit in text[1:])
    if re.fullmatch(r"#(?:[0-9A-Fa-f]{2}){3,4}", text):
        channels = [int(text[i : i + 2], 16) for i in range(1, len(text), 2)]
        return (*channels[:3], channels[3] / 255 if len(channels) == 4 else 1)
    if match := re.fullmatch(r"rgba?\(([^()]+)\)", text):
        channels = [float(part) for part in re.split(r"[ ,/]+", match[1].strip())]
        return (*channels, 1)[:4]
    if match := re.fullmatch(r"color-mix\(in \w+,(.+)\)", text, re.DOTALL):
        return _mixed(*split(match[1]))
    return None


def _mixed(first, second):
    parts = [re.fullmatch(r"(.+?)(?: ([\d.]+)%)?", part) for part in (first, second)]
    shares = [float(part[2]) / 100 if part[2] else None for part in parts]
    if shares[0] is None:
        shares[0] = 1 - shares[1] if shares[1] is not None else 0.5
    if shares[1] is None:
        shares[1] = 1 - shares[0]
    one, two = (parse(part[1].strip()) for part in parts)
    if not one or not two:
        return None
    alpha = one[3] * shares[0] + two[3] * shares[1]
    if not alpha:
        return (0, 0, 0, 0)
    return (
        *(
            (one[i] * one[3] * shares[0] + two[i] * two[3] * shares[1]) / alpha
            for i in range(3)
        ),
        alpha,
    )


def colours(value):
    """Every colour of a ``background``, a ``border`` or an ``outline``."""
    if found := parse(value):
        return [found]
    match = re.search(r"(?:repeating-)?(?:linear|radial|conic)-gradient\((.+)\)", value)
    if match:
        stops = (re.sub(r"(?: [\d.]+(?:%|px))+$", "", stop) for stop in split(match[1]))
        return [colour for stop in stops if (colour := parse(stop))]
    pieces = re.findall(r"(?:color-mix|rgba?)\((?:[^()]|\([^()]*\))*\)|[^\s,()]+", value)
    return [colour for piece in pieces if (colour := parse(piece))][-1:]


# -- Page -------------------------------------------------------------------------


class Page:
    """
    A page in a theme, in light or dark mode, in one state of its elements.

    An automatic page is the one of a site that follows a device in that mode.
    """

    # After the stylesheets of the theme.
    more_sheets = ("search.css",)

    def __init__(
        self,
        theme,
        mode,
        html,
        state=None,
        club=None,
        automatic=False,
        width=SCREEN_WIDTH,
    ):
        self.theme = theme
        self.width = width
        self.club = club or {}
        self.device = mode if automatic else None
        self.soup = BeautifulSoup(html, "html.parser")
        if mode == "dark" and not automatic:
            self.soup.html["class"] = ["dark-mode"]
        if state:
            for element in self.soup.find_all(True):
                element[f"data-{state}"] = ""

    @cached_property
    def styles(self):
        """The declarations of each element that win."""
        found = {}
        names = ("base.css", f"themes/{self.theme}/main.css", *self.more_sheets)
        sheets = rules(*names, device=self.device, width=self.width)
        for important in (False, True):
            for _, selector, declarations in sheets:
                chosen = {
                    name: value
                    for name, value in declarations.items()
                    if ("!important" in value) == important
                }
                for element in selector.select(self.soup) if chosen else ():
                    style = found.setdefault(id(element), {})
                    for name, value in chosen.items():
                        style.pop(name, None)
                        style[name] = value
        # The colours of the club come after the stylesheets.
        root = found.setdefault(id(self.soup.html), {})
        root.update(self.club)
        return found

    def style(self, element):
        return self.styles.get(id(element), {})

    def variable(self, element, name):
        for place in (element, *element.parents):
            if name in self.style(place):
                value = self.filled(place, self.style(place)[name])
                return None if value == "initial" else value
        return None

    def filled(self, element, value):
        """The value with its variables replaced, or None if one is missing."""
        while match := VARIABLE.search(value):
            new = self.variable(element, match[1])
            if new is None:
                if match[2] is None:
                    return None
                new = match[2].strip()
            value = value[: match.start()] + new + value[match.end() :]
        return value.replace("!important", "").strip()

    def property(self, element, *names):
        """The last one declared among the names, with its variables replaced."""
        found = None
        for name, value in self.style(element).items():
            if name in names:
                found = self.filled(element, value)
        return found

    def dimmed(self, element, colour):
        """With the opacity of the element and of what contains it."""
        alpha = colour[3]
        for place in (element, *element.parents):
            # What is hidden, like a closed menu, counts as it is when it opens.
            alpha *= float(self.property(place, "opacity") or 1) or 1
        return (*colour[:3], alpha)

    def paints_its_text(self, element):
        return self.property(element, "background-clip") == "text"

    def fills(self, element):
        value = self.property(element, "background", "background-color")
        return [self.dimmed(element, colour) for colour in colours(value or "")]

    def backgrounds(self, element):
        """The colours that can be behind the content of an element."""
        if element is None or element is self.soup:
            return [WHITE]
        if "background-image" in element.get("style", ""):
            # A photo has any colour, under the layer that the box has inside.
            veil = colours(self.property(element, "box-shadow") or "")[0]
            return [over(veil, photo) for photo in (WHITE, BLACK)]
        behind = self.backgrounds(element.parent)
        own = [] if self.paints_its_text(element) else self.fills(element)
        return [over(colour, one) for colour in own for one in behind] or behind

    def texts(self, element):
        """The colours of the text, still transparent if they are."""
        if self.paints_its_text(element):
            return self.fills(element)
        for place in (element, *element.parents):
            value = self.property(place, "color")
            if value and value not in ("inherit", "currentColor"):
                return [self.dimmed(element, parse(value))]
        return [(0, 0, 0, 1)]

    def text_contrast(self, element):
        return min(
            (ratio(over(colour, one), one), to_hex(over(colour, one)), to_hex(one))
            for colour in self.texts(element)
            for one in self.backgrounds(element)
        )

    def with_own_colour(self, element, *names):
        """The value with the colour of the text in place of ``currentColor``."""
        own = to_hex(self.texts(element)[0])
        return (self.property(element, *names) or "").replace("currentColor", own)

    def border_contrast(self, element):
        """Of the border on both its sides, or of the fill if that is easier to see."""
        border = colours(self.with_own_colour(element, "border", "border-color"))
        return min(
            max(
                ratio(inside, outside),
                *(
                    min(ratio(line, inside), ratio(line, outside))
                    for colour in border
                    for line in [over(colour, inside)]
                ),
                1,
            )
            for inside in self.backgrounds(element)
            for outside in self.backgrounds(element.parent)
        )

    def focus_contrast(self, element):
        """Of the most visible part of the focus mark, on what is around it."""
        inside = (self.property(element, "outline-offset") or "").startswith("-")
        values = [
            self.property(element, name)
            for name in ("outline", "outline-color", "box-shadow")
        ]
        # A field without an outline changes the colour of its border.
        border = self.property(element, "border-color")
        at_rest = [
            self.variable(element, name)
            for name in ("--color-border", "--color-border-control")
        ]
        if values[0] == "none" and border not in at_rest:
            values.append(border)
        own = to_hex(self.texts(element)[0])
        parts = [
            colour
            for value in values
            if value
            for shadow in split(value.replace("currentColor", own))
            for colour in colours(shadow)
        ]
        return min(
            max((ratio(over(part, one), one) for part in parts), default=1)
            for one in self.backgrounds(element if inside else element.parent)
        )
