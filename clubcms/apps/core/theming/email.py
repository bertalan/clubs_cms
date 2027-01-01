"""
The look of the HTML emails, from the theme of the site and the colours of the club.

An email cannot load a stylesheet and is the same for everybody, so it has one look: the
light version of the site or, if the site is dark, the dark one. Every text is readable on
what is behind it, whatever colours the club has chosen.
"""

from dataclasses import dataclass

from wagtail.models import Site

from .colour import (
    BLACK,
    NEAR_BLACK,
    TEXT_MINIMUM,
    UI_MINIMUM,
    WHITE,
    contrast,
    lowest_contrast,
    mix,
    readable,
    text_on,
)
from .resolver import for_settings

# Without quotes, which a template would escape.
FONT = "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif"
# Where the text of a site cannot be read on its backgrounds: the page, the paper, the boxes.
PLAIN = ("#F4F4F7", WHITE, "#F8FAFC")


@dataclass(frozen=True)
class EmailLook:
    page: str
    paper: str
    box: str
    text: str
    muted: str
    heading: str
    link: str
    accent: str
    header: str
    on_header: str
    button: str
    on_button: str

    font = FONT

    @property
    def mode(self) -> str:
        """For ``color-scheme``, so that a program in dark mode does not guess."""
        is_dark = contrast(WHITE, self.paper) > contrast(BLACK, self.paper)
        return "dark" if is_dark else "light"

    @property
    def line(self) -> str:
        return mix(self.paper, self.text, 0.15)

    @property
    def button_style(self) -> str:
        """The colour stays the one of the site. If it is weak on the paper, the edge is not."""
        edge = readable(self.button, (self.paper, self.box), UI_MINIMUM)
        return self._button(self.button, self.on_button, edge)

    @property
    def second_button_style(self) -> str:
        """Only a line, with the colour of the links."""
        return self._button(self.paper, self.link, self.link)

    def _button(self, background, text, line):
        return (
            f"display: inline-block; padding: 10px 24px; background-color: {background}; "
            f"color: {text}; border: 2px solid {line}; border-radius: 6px; "
            f"font-family: {FONT}; font-size: 16px; font-weight: 500; text-decoration: none;"
        )


def look_of(colours: dict[str, str]) -> EmailLook:
    """From the tokens of a theme, such as ``for_settings(site_settings).colours``."""
    page, paper, box = (colours[name] for name in ("bg", "surface", "surface-muted"))
    text = colours["text"]
    if lowest_contrast(text, (paper, box)) < TEXT_MINIMUM:
        (page, paper, box), text = PLAIN, NEAR_BLACK
    behind = (paper, box)
    header, button = colours["nav-bg"], colours["action"]
    return EmailLook(
        page=page,
        paper=paper,
        box=box,
        text=text,
        muted=readable(colours["text-muted"], behind),
        heading=readable(colours["heading"], behind),
        link=readable(colours["link"], behind),
        accent=colours["accent"],
        header=header,
        on_header=_written_on(header, colours["nav-fg"]),
        button=button,
        on_button=_written_on(button, colours["on-action"]),
    )


def _written_on(background, colour):
    return colour if contrast(colour, background) >= TEXT_MINIMUM else text_on(background)


def look_of_site() -> EmailLook:
    """The jobs of the worker have no request: the default site decides, as for the name."""
    from apps.website.models import SiteSettings

    site = Site.objects.filter(is_default_site=True).first()
    return look_of(for_settings(SiteSettings.for_site(site) if site else None).colours)


# The box around a letter is white on the pages of the site, in every theme.
ON_THE_SITE = EmailLook(
    page=WHITE,
    paper=WHITE,
    box="#F8FAFC",
    text="#333333",
    muted="#5B6472",
    heading="#1A1A1A",
    link="#1D4ED8",
    accent="#2563EB",
    header=WHITE,
    on_header=NEAR_BLACK,
    button="#2563EB",
    on_button=WHITE,
)
