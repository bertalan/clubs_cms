"""The theme in the head of the pages."""

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.translation import get_language

from apps.core.theming import registry, resolver

register = template.Library()


def _address(css):
    """
    The address of a stylesheet, with the hash of its content on a live site.

    The hash changes with the content, so visitors never keep an old stylesheet.
    """
    if not css:
        return ""
    try:
        return static(css)
    except ValueError:
        # A theme added without collectstatic: its CSS is missing, the page is not.
        return f"{settings.STATIC_URL}{css}"


@register.inclusion_tag("includes/theme_head.html", takes_context=True)
def theme_head(context):
    """The stylesheet of the theme and the colours of the club."""
    active = resolver.for_request(context.get("request"))
    return {
        "stylesheet": _address(active.theme.legacy_css),
        "colours": active.scheme_css,
    }


@register.inclusion_tag("includes/theme_menu.html", takes_context=True)
def theme_menu(context):
    """
    The menu to try the themes in the browser. Only on demo sites.

    Each choice brings the address of its stylesheet: on a live site it has a hash
    of the content, which the browser cannot guess.
    """
    if not settings.DEMO_SITE:
        return {"themes": []}
    active = resolver.for_request(context.get("request")).theme
    return {
        "themes": [
            {
                "slug": theme.slug,
                "label": theme.label.get(get_language()) or theme.label["en"],
                "stylesheet": _address(theme.legacy_css),
                "active": theme.slug == active.slug,
            }
            for theme in registry.installed().themes.values()
            if theme.stack == "legacy"
        ]
    }


@register.simple_tag(takes_context=True)
def browser_bar_colour(context):
    active = resolver.for_request(context.get("request"))
    return active.app_colours["theme_color"]
