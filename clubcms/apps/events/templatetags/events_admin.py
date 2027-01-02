from django import template

from apps.events.deletion import warning_before_deleting

register = template.Library()


@register.simple_tag
def registrations_that_go(items):
    """For the question about a list of pages: each item of Wagtail has the page in ``item``."""
    return warning_before_deleting([item["item"] for item in items])
