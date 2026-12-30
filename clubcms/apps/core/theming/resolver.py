"""
The theme of a site and its colours.

Pages, the web app manifest and any other consumer outside the CSS take their
colours from here, so that they always agree.
"""

import logging
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders

from . import registry
from .colour import WHITE, readable, text_on, typed_colour
from .manifest import Theme, load
from .tokens import PAGE_BACKGROUNDS, checked_css

logger = logging.getLogger(__name__)

STARTER = Path(__file__).parent / "starter"

# The fields of ColorScheme that fill buttons and bands, and that also write.
SCHEME_FILLS = ("primary", "secondary", "accent")


@dataclass(frozen=True)
class ActiveTheme:
    theme: Theme
    site_settings: object
    # Fields of ColorScheme with a colour, or empty without a scheme.
    scheme: dict[str, str]
    is_dark: bool
    # Why the theme is not the one in the settings, or empty.
    problem: str = ""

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
        ``--club-primary-ink``. ``--club-primary-on-white`` is for the buttons that
        are white in light and in dark mode.
        """
        variables = {
            f"--color-{field.replace('_', '-')}": colour
            for field, colour in self.scheme.items()
        }
        page = [self.colours[name] for name in PAGE_BACKGROUNDS] if self.scheme else []
        for field in SCHEME_FILLS:
            if colour := self.scheme.get(field):
                variables[f"--club-{field}"] = colour
                variables[f"--club-on-{field}"] = text_on(colour)
                variables[f"--club-{field}-ink"] = readable(colour, page)
        if primary := self.scheme.get("primary"):
            variables["--club-primary-on-white"] = readable(primary, [WHITE])
        return checked_css(variables)


def for_request(request) -> ActiveTheme:
    """The theme of the page that is being served. Kept on the request."""
    if request is None:
        return for_settings(None)
    if not hasattr(request, "_active_theme"):
        request._active_theme = for_settings(_settings_of(request))
    return request._active_theme


def for_settings(site_settings) -> ActiveTheme:
    """The theme of a site, or the fallback if its own cannot be used."""
    scheme = getattr(site_settings, "color_scheme", None)
    found = {
        "site_settings": site_settings,
        "scheme": scheme.colours() if scheme else {},
        "is_dark": bool(scheme and scheme.is_dark_mode),
    }
    if site_settings is None:
        return ActiveTheme(fallback(), **found)
    slug = site_settings.theme
    theme = registry.get(slug)
    if theme and theme.stack == "legacy":
        return ActiveTheme(theme, **found)
    # Pages have no common stylesheet yet: a theme without its own CSS is bare.
    problem = "needs the common stylesheet" if theme else "is missing or has errors"
    _log_once(slug, problem)
    return ActiveTheme(fallback(), **found, problem=problem)


def fallback() -> Theme:
    """
    A theme that is always there, whatever happens to the folders.

    If its manifest is broken, the pages keep its stylesheet and only the
    colours outside the CSS change.
    """
    slug = settings.FALLBACK_THEME
    theme = registry.get(slug)
    if theme and theme.stack == "legacy":
        return theme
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


@lru_cache(maxsize=1)
def _starter():
    return load(STARTER)


@lru_cache(maxsize=32)
def _log_once(slug, problem):
    logger.error(
        "Theme %r %s: the site uses %r.", slug, problem, settings.FALLBACK_THEME
    )
