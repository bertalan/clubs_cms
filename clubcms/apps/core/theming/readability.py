"""
Which texts of a site are hard to read, in words for the staff.

Only a warning: nothing here stops who saves the colours.
"""

from dataclasses import dataclass

from django.utils.formats import number_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .contract import contrast_pairs, pairs_of
from .tokens import STATES

NAMES = {
    "text": gettext_lazy("Text"),
    "text-muted": gettext_lazy("Secondary text"),
    "heading": gettext_lazy("Headings"),
    "link": gettext_lazy("Links"),
    "link-hover": gettext_lazy("Links under the pointer"),
    "accent-text": gettext_lazy("Highlighted text"),
    "on-brand": gettext_lazy("Text on the main colour"),
    "on-action": gettext_lazy("Text of the buttons"),
    "on-action-hover": gettext_lazy("Text of the buttons under the pointer"),
    "nav-fg": gettext_lazy("Text of the menu"),
    "nav-fg-active": gettext_lazy("Current page in the menu"),
    "footer-fg": gettext_lazy("Text of the footer"),
    "footer-muted": gettext_lazy("Secondary text of the footer"),
    "footer-link": gettext_lazy("Links of the footer"),
    **{f"{state}-fg": gettext_lazy("Messages of the site") for state in STATES},
    "focus": gettext_lazy("Outline that shows where the keyboard is"),
    "action-edge": gettext_lazy("Edge of the main buttons"),
}


@dataclass(frozen=True)
class WeakSpot:
    name: str
    ratio: str
    minimum: float

    def __str__(self):
        return _("%(name)s: contrast %(ratio)s:1, the minimum is %(minimum)s:1") % {
            "name": self.name,
            "ratio": number_format(self.ratio),
            "minimum": number_format(self.minimum),
        }


def of_theme(theme) -> list[WeakSpot]:
    """With the theme's own colours."""
    return _worst(pair for mode in theme.modes for pair in contrast_pairs(theme, mode))


def of_club(active) -> list[WeakSpot]:
    """
    What becomes hard to read because of the colours of the club.

    A weak text of the theme itself counts only if the club gives it another
    colour, or a background that makes it worse.
    """
    if not active.scheme:
        return []
    theme, mode = active.theme, active.mode
    own, shown = theme.values(mode), theme.shown(mode, active.scheme)
    before = {str(pair): pair.ratio for pair in pairs_of(theme, mode, own)}
    return _worst(
        pair
        for pair in pairs_of(theme, mode, shown)
        if shown[pair.foreground] != own[pair.foreground]
        or pair.ratio < before[str(pair)]
    )


def _worst(pairs):
    """One line for each text that fails, with its lowest contrast."""
    worst = {}
    for pair in pairs:
        if pair.fails:
            name = NAMES[pair.foreground]
            if name not in worst or pair.ratio < worst[name].ratio:
                worst[name] = pair
    return [
        WeakSpot(name, pair.shown_ratio, pair.minimum) for name, pair in worst.items()
    ]


def by_scheme(active) -> list[tuple[str, list[WeakSpot]]]:
    """The names of the colour schemes that a site shows, if they have weak spots."""
    found = [(version.scheme_name, of_club(version)) for _media, version in active.versions]
    return [(name, spots) for name, spots in found if spots]


def club_warning(active) -> str:
    """One sentence for each colour scheme, for the message after saving, or empty."""
    return " ".join(
        "{} {}.".format(
            _("The colours “%(colours)s” make some texts hard to read with the theme “%(theme)s”:")
            % {"colours": name, "theme": active.label},
            "; ".join(map(str, spots)),
        )
        for name, spots in by_scheme(active)
    )
