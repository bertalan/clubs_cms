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
from .colour import typed_colour
from .manifest import Theme, load
from .tokens import checked_css

logger = logging.getLogger(__name__)

STARTER = Path(__file__).parent / "starter"
# In the session of the person who tries a theme.
TRIAL_KEY = "theme_on_trial"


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

    @property
    def label(self) -> str:
        return models.in_language(self.theme.label)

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
        """The variables that the club's colours replace in the current CSS."""
        return checked_css(
            {
                f"--color-{field.replace('_', '-')}": colour
                for field, colour in self.scheme.items()
            }
        )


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
    scheme = getattr(site_settings, "color_scheme", None)
    found = {
        "site_settings": site_settings,
        "scheme": scheme.colours() if scheme else {},
        "is_dark": bool(scheme and scheme.is_dark_mode),
    }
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


@lru_cache(maxsize=1)
def _starter():
    return load(STARTER)


@lru_cache(maxsize=32)
def _log_once(slug, problem):
    logger.error(
        "Theme %r %s: the site uses %r.", slug, problem, settings.FALLBACK_THEME
    )
