"""What goes with an account, on the pages of Wagtail that ask before they delete it."""

from django import template
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.members import deletion

register = template.Library()


@register.simple_tag
def what_goes_with(person):
    """A list, or nothing if there is nothing to say."""
    context = deletion.consequences(person)
    rows = render_to_string("admin/members/consequences.html", context).strip()
    if context["to_refund"]:
        rows = format_html("<li>{}</li>", deletion.why_not_yet()) + mark_safe(rows)
    return format_html("<ul>{}</ul>", mark_safe(rows)) if rows else ""
