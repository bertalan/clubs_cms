"""The theme in the head of the pages."""

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html, format_html_join

from apps.core.theming import resolver
from apps.core.theming.models import Theme

register = template.Library()


def _address(name):
    """
    The address of a file of the theme, with the hash of its content on a live site.

    The hash changes with the content, so visitors never keep an old file.
    """
    if not name:
        return ""
    try:
        return static(name)
    except ValueError:
        # A theme added without collectstatic: its files are missing, the page is not.
        return f"{settings.STATIC_URL}{name}"


@register.inclusion_tag("includes/theme_head.html", takes_context=True)
def theme_head(context):
    """The stylesheets, the first fonts of the theme and the colours of the club."""
    active = resolver.for_request(context.get("request"))
    theme = active.theme
    return {
        "follows_device": bool(active.dark_version),
        "base": _address(active.stylesheet("css/base.css")),
        "stylesheet": _address(active.stylesheet(theme.legacy_css)),
        "fonts": [
            _address(f"themes/{theme.slug}/{name}")
            for name in theme.files.get("preload", [])
        ],
        "colours": [(media, version.scheme_css) for media, version in active.versions],
    }


@register.simple_tag(takes_context=True)
def page_is_dark(context):
    """If the server already knows it. An automatic page leaves it to the device."""
    return resolver.for_request(context.get("request")).is_dark


@register.inclusion_tag("includes/theme_menu.html", takes_context=True)
def theme_menu(context):
    """
    The menu to try the themes in the browser. Only on demo sites.

    Each choice brings the address of its stylesheet: on a live site it has a hash
    of the content, which the browser cannot guess.
    """
    if not settings.DEMO_SITE:
        return {"themes": []}
    active = resolver.for_request(context.get("request"))
    if active.is_trial:
        # The choice kept in the browser would replace the theme on trial.
        return {"themes": []}
    return {
        "themes": [
            {
                "slug": theme.slug,
                "label": theme.label,
                "stylesheet": _address(active.stylesheet(theme.definition.legacy_css)),
                "active": theme.slug == active.theme.slug,
            }
            for theme in Theme.objects.all()
            if theme.is_usable and (theme.is_enabled or theme.slug == active.theme.slug)
        ]
    }


@register.inclusion_tag("includes/theme_trial_bar.html", takes_context=True)
def theme_trial_bar(context):
    """Says that the theme is on trial, and how to stop."""
    request = context.get("request")
    active = resolver.for_request(request)
    if not active.is_trial:
        return {}
    return {"label": active.label, "path": request.get_full_path()}


@register.filter
def token(colours, name):
    """The colour with this name: ``{{ colours|token:'nav-bg' }}``."""
    return colours[name]


@register.simple_tag(takes_context=True)
def browser_bar(context):
    """Its colour, which is also the one of the bar of the installed app."""
    active = resolver.for_request(context.get("request"))
    bars = [(media, one.app_colours["theme_color"]) for media, one in active.versions]
    if len({colour for _, colour in bars}) == 1:
        bars = [("", bars[0][1])]
    return format_html_join(
        "\n    ",
        '<meta name="theme-color"{} content="{}">',
        ((format_html(' media="{}"', media) if media else "", colour) for media, colour in bars),
    )
