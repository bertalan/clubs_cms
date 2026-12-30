"""
The themes installed on this server.

Each folder in ``settings.THEME_DIRS`` holds one theme for each subfolder. The
folders are read once for each process: restart it after changing a manifest.
A theme with an error is left out and never stops the site.
"""

import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders

from .manifest import FILE_NAME, ManifestError, Theme, load

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Registry:
    themes: dict[str, Theme] = field(default_factory=dict)
    # Path of the manifest: what is wrong with it.
    broken: dict[Path, list[str]] = field(default_factory=dict)


def installed() -> Registry:
    return _scan(tuple(Path(folder) for folder in settings.THEME_DIRS))


def get(slug: str) -> Theme | None:
    """The theme with this name. The name never becomes part of a path."""
    return installed().themes.get(slug)


def load_installed(folder: Path) -> Theme:
    """``load``, plus what only this server can tell."""
    theme = load(folder)
    if theme.legacy_css and not finders.find(theme.legacy_css):
        raise ManifestError(
            [f"migration.legacy_css: {theme.legacy_css} is not in the static files"]
        )
    return theme


@lru_cache(maxsize=8)
def _scan(roots):
    registry = Registry()
    for root in roots:
        for folder in _theme_folders(root):
            try:
                theme = load_installed(folder)
                if theme.slug in registry.themes:
                    other = registry.themes[theme.slug].folder
                    raise ManifestError([f"slug: {other} has the same one"])
            except ManifestError as error:
                path = folder / FILE_NAME
                registry.broken[path] = error.errors
                for line in error.errors:
                    logger.error("Theme left out. %s: %s", path, line)
            else:
                registry.themes[theme.slug] = theme
    return registry


def _theme_folders(root):
    try:
        return sorted(
            path
            for path in root.iterdir()
            if path.is_dir() and not path.name.startswith(("_", "."))
        )
    except OSError as error:
        logger.error("The folder of the themes cannot be read: %s", error)
        return []
