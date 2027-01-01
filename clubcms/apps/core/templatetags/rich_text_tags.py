"""The links inside the texts that staff write."""

import re

from django import template

register = template.Library()

# A link with a class of its own has its own look: a button, or what an embed brings.
LINK = re.compile(r"<a(?=\s)(?![^>]*\sclass=)", re.IGNORECASE)


@register.filter
def mark_links(html):
    """
    Each link gets the class ``text-link``, which base.css underlines.

    Every rich text has it from templates/wagtailcore/shared/richtext.html, so the stylesheets
    can tell the links of a text from the ones of menus, cards and lists.
    """
    return LINK.sub('<a class="text-link"', html)
