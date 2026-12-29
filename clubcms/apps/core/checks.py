"""System checks for settings that go wrong without an error message."""

from pathlib import Path

from django.conf import settings
from django.core.checks import Error, register


@register()
def private_media_is_not_public(app_configs, **kwargs):
    private = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    return [
        Error(
            f"PRIVATE_MEDIA_ROOT is inside {name}, which the web server publishes.",
            hint="Choose a folder outside it and move there the files it already has.",
            id="core.E001",
        )
        for name in ("MEDIA_ROOT", "STATIC_ROOT")
        if getattr(settings, name)
        and private.is_relative_to(Path(getattr(settings, name)).resolve())
    ]
