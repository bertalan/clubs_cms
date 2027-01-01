"""
The theme of a site and its colours.

Pages, the web app manifest and any other consumer outside the CSS take their
colours from here, so that they always agree. The themes come from the table at
every request: a change reaches all the processes at once.
"""

import logging
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders

from . import models
from .automatic import DARK, LIGHT, automatic, problem_of
from .colour import (
    BLACK,
    UI_MINIMUM,
    WHITE,
    contrast,
    mix,
    readable,
    text_on,
    typed_colour,
)
from .manifest import Theme, load
from .tokens import PAGE_BACKGROUNDS, checked_css

logger = logging.getLogger(__name__)

STARTER = Path(__file__).parent / "starter"
# In the session of the person who tries a theme.
TRIAL_KEY = "theme_on_trial"

# The fields of ColorScheme that fill buttons and bands, and that also write.
SCHEME_FILLS = ("primary", "secondary", "accent")
# What stays light in dark mode: the white buttons and the membership card.
PAPER = (WHITE, "#F5EFE6")
# Of white text on the veil of a photo. More than for a text on the page, because the
# veil lets some of the photo through.
VEIL_MINIMUM = 9
# The header of the theme clubs and the rows of its menus: the club cannot change them.
BLACK_HEADER = ("#0A0A0A", "#1A1A1A", "#252525")
# The cards of the plans in the theme zen, after the first: these too stay as they are.
COLOURED_CARDS = ("#FFD700", "#00BFFF")
# What a state writes, on a light and on a dark page. A club does not choose these, but
# its page can be light in a theme that is dark, or grey enough to need another tone.
STATE_INKS = {
    "success": ("#047F38", "#22C55E"),
    "danger": ("#D32F2F", "#F87171"),
    "warning": ("#92400E", "#FBBF24"),
    "federated": ("#A65200", "#FFB74D"),
}


@dataclass(frozen=True)
class ActiveTheme:
    theme: Theme
    site_settings: object
    # Fields of ColorScheme with a colour, or empty without a scheme.
    scheme: dict[str, str]
    is_dark: bool
    # Why the theme is not the one in the settings, or empty.
    problem: str = ""
    # Only the person who is trying it sees this theme.
    is_trial: bool = False
    scheme_name: str = ""
    # What a device in dark mode shows, if the site follows the device. All the rest here
    # is then the light version, which is also for what is the same for everybody: the
    # membership card, the emails and the installed app.
    dark_version: "ActiveTheme | None" = None

    @property
    def label(self) -> str:
        return models.in_language(self.theme.label)

    @property
    def versions(self) -> list[tuple[str, "ActiveTheme"]]:
        """What a page can look like, each with the media query that chooses it."""
        if not self.dark_version:
            return [("", self)]
        return [(LIGHT, self), (DARK, self.dark_version)]

    def stylesheet(self, name: str) -> str:
        """The version of a stylesheet that the pages of this site load."""
        return automatic(name) if self.dark_version else name

    @property
    def mode(self) -> str:
        """Always one that the theme declares."""
        wanted = "dark" if self.is_dark else "light"
        return wanted if wanted in self.theme.modes else self.theme.modes[0]

    @cached_property
    def colours(self) -> dict[str, str]:
        """
        Every token with its final value, for example ``colours["nav-bg"]``.

        For what cannot use the CSS variables of the page: the app on the phone,
        emails, images. The keys are the names of the tokens in themes/README.md.
        """
        return self.theme.values(self.mode, self.scheme)

    @property
    def app_colours(self) -> dict[str, str]:
        """
        The browser bar and the opening screen of the installed app.

        The colours in the site settings win, if they are colours.
        """
        bar = typed_colour(getattr(self.site_settings, "pwa_theme_color", None))
        screen = typed_colour(getattr(self.site_settings, "pwa_background_color", None))
        return {
            "background_color": screen or self.colours["bg"],
            "theme_color": bar or self.colours["nav-bg"],
        }

    @property
    def scheme_css(self) -> dict[str, str]:
        """
        The variables that the club's colours replace in the current CSS.

        The stylesheets have their own text for each colour that fills something,
        and a darker or lighter version for when that colour writes on the page. For
        the colours of a club they are computed here: ``--club-on-primary`` and
        ``--club-primary-ink``. ``--club-primary-on-white`` is for what is white
        or cream in light and in dark mode, ``--club-photo-veil`` for the veil of a
        photo under white text, ``--club-secondary-on-primary`` and
        ``--club-accent-on-primary`` for the header and the footer,
        ``--club-accent-band`` for the end of a gradient under the same text,
        ``--club-secondary-on-black`` for a header that is always black, and
        ``--club-border-control`` for the borders of the fields.

        ``--club-primary-edge`` and the like are for the border of a button that the colour
        fills, which has to be easy to tell from the page, and ``--club-primary-on-cards``
        for the same border on the coloured cards of the theme zen.

        A theme may be made for a dark page only, and the page of the club be light:
        ``--club-color-scheme`` says which one it is, ``--club-text`` and
        ``--club-text-muted`` are the texts of the club for where a theme has its own,
        and ``--club-success-ink`` and the like write the states of STATE_INKS.
        """
        variables = {
            f"--color-{field.replace('_', '-')}": colour
            for field, colour in self.scheme.items()
        }
        page = [self.colours[name] for name in PAGE_BACKGROUNDS] if self.scheme else []
        # The row of a list under the pointer has a light tint.
        rows = [mix(one, text_on(one), 0.05) for one in page]
        for field in SCHEME_FILLS:
            if colour := self.scheme.get(field):
                variables[f"--club-{field}"] = colour
                variables[f"--club-on-{field}"] = text_on(colour)
                variables[f"--club-{field}-ink"] = readable(colour, page + rows)
                variables[f"--club-{field}-edge"] = readable(colour, page + rows, UI_MINIMUM)
                variables[f"--club-{field}-on-cards"] = readable(
                    colour, [*page, *COLOURED_CARDS], UI_MINIMUM
                )
        if primary := self.scheme.get("primary"):
            variables["--club-primary-on-white"] = readable(primary, PAPER)
            variables["--club-photo-veil"] = readable(primary, [WHITE], VEIL_MINIMUM)
            # The rows of a menu and the round links are a little lighter or darker.
            band = [primary, mix(primary, WHITE, 0.15), mix(primary, BLACK, 0.05)]
            for field in ("secondary", "accent"):
                if colour := self.scheme.get(field):
                    variables[f"--club-{field}-on-primary"] = readable(colour, band)
            if accent := self.scheme.get("accent"):
                variables["--club-accent-band"] = readable(accent, [text_on(primary)])
        if secondary := self.scheme.get("secondary"):
            variables["--club-secondary-on-black"] = readable(secondary, BLACK_HEADER)
        if text := self.scheme.get("text_primary"):
            variables["--club-text"] = text
            variables["--club-border-control"] = readable(
                mix(page[0], text, 0.45), page, UI_MINIMUM
            )
        if muted := self.scheme.get("text_muted"):
            variables["--club-text-muted"] = muted
        if page:
            is_dark = contrast(WHITE, page[0]) > contrast(BLACK, page[0])
            variables["--club-color-scheme"] = "dark" if is_dark else "light"
            for state, inks in STATE_INKS.items():
                variables[f"--club-{state}-ink"] = readable(inks[is_dark], page + rows)
        return checked_css(variables)


def for_request(request) -> ActiveTheme:
    """The theme of the page that is being served. Kept on the request."""
    if request is None:
        return for_settings(None)
    if not hasattr(request, "_active_theme"):
        request._active_theme = for_settings(_settings_of(request), trial_of(request))
    return request._active_theme


def trial_of(request) -> str:
    """The theme that this person is trying in this browser, or empty."""
    session = getattr(request, "session", None)
    slug = session.get(TRIAL_KEY, "") if session is not None else ""
    # Asked at every page: who loses the permission is back on the site's theme.
    user = getattr(request, "user", None)
    return slug if slug and user and user.has_perm(models.PERMISSION) else ""


def for_settings(site_settings, trial="") -> ActiveTheme:
    """
    The theme of a site, or the fallback if its own cannot be used.

    It does not matter here if the theme is on: that is about who can choose it,
    and must never change the look of a site that already has it.
    """
    active = _without_scheme(site_settings, trial)
    if site_settings is None:
        return active
    scheme = site_settings.color_scheme
    wanted = site_settings.appearance == "auto"
    if not (wanted and _follows_device(active.theme.legacy_css)):
        # The colours of a club are made for one version: that is the one to show.
        is_dark = scheme.is_dark_mode if scheme else site_settings.appearance == "dark"
        return _with_scheme(active, scheme, is_dark)
    schemes = [one for one in (site_settings.color_scheme_dark, scheme) if one]
    dark = next((one for one in schemes if one.is_dark_mode), None)
    light = next((one for one in schemes if not one.is_dark_mode), None)
    return replace(
        _with_scheme(active, light, False), dark_version=_with_scheme(active, dark, True)
    )


def _with_scheme(active, scheme, is_dark):
    colours, name = (scheme.colours(), scheme.name) if scheme else ({}, "")
    return replace(active, scheme=colours, scheme_name=name, is_dark=is_dark)


def _without_scheme(site_settings, trial):
    found = {"site_settings": site_settings, "scheme": {}, "is_dark": False}
    if site_settings is None:
        return ActiveTheme(fallback(), **found)
    slug = site_settings.theme
    rows = models.Theme.objects.in_bulk({slug, trial}, field_name="slug")
    if trial in rows and rows[trial].is_usable:
        return ActiveTheme(rows[trial].definition, **found, is_trial=True)
    row = rows.get(slug)
    if row and row.is_usable:
        return ActiveTheme(row.definition, **found)
    problem = (
        "needs the common stylesheet"
        if row and row.definition
        else "is missing or has errors"
    )
    _log_once(slug, problem)
    return ActiveTheme(fallback(), **found, problem=problem)


def fallback() -> Theme:
    """
    A theme that is always there, whatever happens to the folders and the table.

    If its manifest is broken, the pages keep its stylesheet and only the
    colours outside the CSS change.
    """
    slug = settings.FALLBACK_THEME
    row = models.Theme.objects.filter(slug=slug).first()
    if row and row.is_usable:
        return row.definition
    return replace(_starter(), legacy_css=_stylesheet(slug))


def _settings_of(request):
    from wagtail.models import Site

    from apps.website.models import SiteSettings

    if Site.find_for_request(request) is None:
        return None
    return SiteSettings.for_request(request)


@lru_cache(maxsize=8)
def _stylesheet(slug):
    css = f"css/themes/{slug}/main.css"
    return css if finders.find(css) else ""


@lru_cache(maxsize=8)
def _follows_device(stylesheet):
    """If not, the site is light for everybody: half a dark page is hard to read."""
    problem = problem_of(stylesheet)
    if problem:
        logger.error("%s cannot follow the device: %s", stylesheet, problem)
    return not problem


@lru_cache(maxsize=1)
def _starter():
    return load(STARTER)


@lru_cache(maxsize=32)
def _log_once(slug, problem):
    logger.error(
        "Theme %r %s: the site uses %r.", slug, problem, settings.FALLBACK_THEME
    )
