"""
The table of the themes: which ones exist and which are on.

The pages read a theme from here, so every process sees a change at the next
request. ``sync`` copies the manifests from the folders.
"""

import logging
from pathlib import Path

from django.db import models
from django.utils.functional import cached_property
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from .manifest import ManifestError, parse
from .manifest import Theme as Definition

logger = logging.getLogger(__name__)

PERMISSION = "core.manage_themes"


def in_language(texts: dict[str, str]) -> str:
    """A text of the manifest in the language of now, or in English."""
    return texts.get(get_language()) or texts.get("en", "")


def theme_choices(current: str) -> list[tuple[str, str]]:
    """
    What a site can choose: the themes that are on, and the one that it has.

    The second is there whatever its state, so that saving something else in the
    same form does not change the look of the site.
    """
    rows = [
        row
        for row in Theme.objects.all()
        if row.slug == current or (row.is_enabled and row.is_usable)
    ]
    choices = {row.slug: row.label for row in rows if row.is_usable}
    if current and current not in choices:
        name = next((row.label for row in rows if row.slug == current), current)
        choices[current] = _("%(theme)s (cannot be used now)") % {"theme": name}
    return list(choices.items())


class Theme(models.Model):
    class Origin(models.TextChoices):
        FOLDER = "folder", "Folder"
        UPLOADED = "uploaded", "Uploaded"

    slug = models.CharField(max_length=20, unique=True)
    origin = models.CharField(
        max_length=10, choices=Origin, default=Origin.FOLDER, editable=False
    )
    # Off: nobody can choose it. A site that already uses it keeps its look.
    is_enabled = models.BooleanField(default=False, editable=False)
    # The last theme.toml that could be read.
    manifest = models.JSONField(default=dict, editable=False)
    # What is wrong with the theme.toml of now, one line for each problem.
    errors = models.JSONField(default=list, editable=False)
    is_missing = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["slug"]
        verbose_name = _("Theme")
        verbose_name_plural = _("Themes")
        default_permissions = ()
        permissions = [("manage_themes", "Can manage the themes")]

    def __str__(self):
        return str(self.label)

    @cached_property
    def definition(self) -> Definition | None:
        """
        The theme, checked again: the data may be older than the contract.

        None if it cannot be used.
        """
        if self.is_missing or self.errors:
            return None
        try:
            return parse(self.manifest, Path(self.slug))
        except ManifestError as error:
            logger.error("The row of the theme %s is not valid: %s", self.slug, error)
            return None

    @property
    def problem(self):
        """Why no site can use this theme now, or empty."""
        if self.is_missing:
            return _("Its folder is no longer on the server.")
        if self.definition is None:
            return _("Its theme.toml file has errors.")
        if self.definition.stack != "legacy":
            # Without its own CSS a page of today would be bare.
            return _("It needs the common stylesheet, which this version does not have yet.")
        return ""

    @property
    def is_usable(self) -> bool:
        return not self.problem

    @property
    def label(self) -> str:
        """Known also for a theme that is missing or has errors."""
        return in_language(self.manifest.get("label", {})) or self.slug

    @property
    def description(self) -> str:
        return in_language(self.manifest.get("description", {}))
