"""System checks for settings that go wrong without an error message."""

import os
from ipaddress import ip_network
from pathlib import Path

from django.conf import settings
from django.core.checks import Error, Warning, register

from apps.core.theming import registry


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


@register()
def trusted_proxies_are_usable(app_configs, **kwargs):
    """Without a good value every visitor has the address of the proxy."""
    hint = (
        "List the addresses or networks of the web servers in front of the site,"
        " such as 127.0.0.1 or 10.0.0.0/24. Otherwise all visitors share the same"
        " rate limits."
    )
    messages = []
    for value in settings.TRUSTED_PROXY_IPS:
        try:
            ip_network(value)
        except ValueError as error:
            messages.append(Error(f"TRUSTED_PROXY_IPS: {error}.", hint=hint, id="core.E002"))
    if not settings.TRUSTED_PROXY_IPS and not settings.DEBUG:
        messages.append(Warning("TRUSTED_PROXY_IPS is empty.", hint=hint, id="core.W001"))
    return messages


@register()
def sender_is_set(app_configs, **kwargs):
    if settings.DEBUG or os.environ.get("DEFAULT_FROM_EMAIL"):
        return []
    return [
        Warning(
            f"DEFAULT_FROM_EMAIL is not set: emails leave from {settings.DEFAULT_FROM_EMAIL}.",
            hint="Set a sender that your mail server accepts.",
            id="core.W002",
        )
    ]


@register()
def member_email_language_is_known(app_configs, **kwargs):
    """With an unknown language the emails leave untranslated."""
    languages = dict(settings.LANGUAGES)
    if settings.MEMBER_EMAIL_LANGUAGE in languages:
        return []
    return [
        Error(
            f"MEMBER_EMAIL_LANGUAGE: the site has no language {settings.MEMBER_EMAIL_LANGUAGE!r}.",
            hint=f"Use one of {', '.join(languages)}.",
            id="core.E003",
        )
    ]


@register()
def notification_age_limit_is_positive(app_configs, **kwargs):
    """With 0 or less every notification is too old and none is sent."""
    if settings.NOTIFICATION_MAX_AGE_HOURS > 0:
        return []
    return [
        Error(
            "NOTIFICATION_MAX_AGE_HOURS must be greater than 0.",
            hint="Remove it to use the default of 48 hours.",
            id="core.E004",
        )
    ]


@register()
def demo_reset_is_usable(app_configs, **kwargs):
    if settings.DEMO_RESET_MINUTES < 0:
        return [
            Error(
                "DEMO_RESET_MINUTES must be 0 or more.",
                hint="Remove it to turn off the automatic reload of the demo.",
                id="core.E005",
            )
        ]
    if settings.DEMO_RESET_MINUTES and not settings.DEMO_SITE:
        return [
            Warning(
                "DEMO_RESET_MINUTES has no effect without DEMO_SITE.",
                hint="Remove it, unless this is a demo site with nothing to lose.",
                id="core.W004",
            )
        ]
    return []


@register()
def demo_limits_are_usable(app_configs, **kwargs):
    names = (
        "DEMO_PHOTO_MAX_MB", "DEMO_PHOTO_WIDTH", "DEMO_PHOTO_HEIGHT",
        "DEMO_UPLOAD_MAX_MB", "DEMO_UPLOAD_MAX_FILES", "DEMO_UPLOAD_TOTAL_MB",
    )
    problems = [f"{name} must be 1 or more." for name in names if getattr(settings, name) < 1]
    if settings.DEMO_UPLOAD_TOTAL_MB < settings.DEMO_UPLOAD_MAX_MB:
        problems.append("DEMO_UPLOAD_TOTAL_MB is less than DEMO_UPLOAD_MAX_MB.")
    if settings.DEMO_PHOTO_WIDTH < settings.DEMO_PHOTO_HEIGHT:
        problems.append("DEMO_PHOTO_WIDTH is less than DEMO_PHOTO_HEIGHT.")
    return [
        Error(problem, hint="Remove it to use the default value.", id="core.E006")
        for problem in problems
    ]


@register()
def themes_are_valid(app_configs, **kwargs):
    """
    A theme with errors is left out, and a site that uses it changes its look.

    Not an error: it must not stop the commands of a site that still works.
    """
    return [
        Warning(
            f"{path}: {problem}",
            hint="Run manage.py check_theme. The site works without this theme.",
            id="core.W003",
        )
        for path, problems in registry.installed().broken.items()
        for problem in problems
    ]
