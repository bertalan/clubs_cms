"""What the pages of a demo site say more than the ones of a club."""

from django import template
from django.conf import settings

from apps.core.demo.photos import in_current_language
from apps.core.mail import email_note

register = template.Library()

# After a text that promises an email.
register.simple_tag(email_note, name="email_note")
# For the texts that the site has once for all its languages, such as the hours of the club.
register.filter("in_current_language", in_current_language)


@register.simple_tag
def is_demo_site():
    return settings.DEMO_SITE


@register.filter
def photo_caption(image):
    """Its title. A photo of the demo has a technical one, so its description instead."""
    is_technical = image.title.startswith("Demo: ") and image.description
    return photo_description(image) if is_technical else image.title


@register.filter
def photo_description(image):
    """
    What it shows, for its alt. Empty when nobody described it: its title does not take the
    place of the description, because it is often the name of the file.
    """
    return in_current_language(image.description)


@register.inclusion_tag("includes/demo_bar.html")
def demo_bar(code_url=""):
    """The bar at the top of every page of a demo site. On any other site it is empty."""
    from apps.core.demo import automatic

    if not settings.DEMO_SITE:
        return {}
    return {"is_demo_site": True, "code_url": code_url, **automatic.countdown()}
