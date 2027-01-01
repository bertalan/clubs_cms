"""For a page whose text is not in the language of the menu: see apps/core/languages.py."""

from django import template
from django.utils.html import format_html
from django.utils.translation import get_language
from django.utils.translation import gettext as _

from apps.core.languages import (
    READING_IN,
    language_of_text,
    public_address,
    route_of,
)
from apps.website.models import SiteSettings

register = template.Library()


@register.simple_tag(takes_context=True)
def text_lang(context, page):
    """
    The ``lang`` of an element with the text of *page*, if the rest is in another language.

    Usage::

        <h1{% text_lang page %}>{{ page.title }}</h1>
    """
    request = context.get("request")
    if not request or not getattr(page, "locale_id", None):
        return ""
    language = language_of_text(request, page)
    return "" if language == get_language() else format_html(' lang="{}"', language)


@register.inclusion_tag("includes/untranslated_notice.html", takes_context=True)
def untranslated_notice(context):
    """That the page is not in the language of the menu, and how to ask for it."""
    request = context.get("request")
    if not request or "error_status" in context or getattr(request, "is_preview", False):
        return {}
    found = route_of(request)
    if found is None:
        return {}
    page = found.page
    written_in = language_of_text(request, page)
    if written_in == get_language():
        return {}
    return {
        "request": request,
        "LANGUAGE_CODE": get_language(),
        "reading_in": READING_IN.get(written_in, ""),
        "inbox": SiteSettings.for_request(request).inbox,
        # Translators: each language writes its own name in place of "English". The staff
        # reads which translation is missing from the language of this message too.
        "subject": _("Page to translate: %(title)s") % {"title": page.title},
        "message": _(
            "Hello,\n\nI would like to read this page in English:\n\n%(title)s\n%(address)s\n"
        )
        % {
            "title": page.title,
            "address": request.build_absolute_uri(public_address(request, page)),
        },
    }
