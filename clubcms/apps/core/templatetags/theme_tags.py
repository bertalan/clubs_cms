"""The theme in the head of the pages."""

from django import template
from django.templatetags.static import static

from apps.core.theming import resolver

register = template.Library()


@register.inclusion_tag("includes/theme_head.html", takes_context=True)
def theme_head(context):
    """The stylesheet of the theme and the colours of the club."""
    active = resolver.for_request(context.get("request"))
    folder, _, name = active.theme.legacy_css.rpartition("/")
    return {
        # An address that ends with "/" gets no hash from the storage. The theme
        # selector of the footer swaps the folder in the address, and with a hash
        # it would ask for files that do not exist.
        "stylesheet": static(f"{folder}/") + name if name else "",
        "colours": active.scheme_css,
    }


@register.simple_tag(takes_context=True)
def browser_bar_colour(context):
    active = resolver.for_request(context.get("request"))
    return active.app_colours["theme_color"]
