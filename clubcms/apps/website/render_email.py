"""
Render newsletter StreamField blocks to email-safe inline-styled HTML.

Email clients (especially Outlook, Gmail) strip ``<style>`` tags and most
CSS.  Every element therefore uses inline ``style`` attributes and
table-based layout to ensure consistent rendering.
"""

import re
from html import unescape

from django.utils.html import format_html, strip_tags
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from wagtail.rich_text import expand_db_html

from apps.core.email_links import complete_address, complete_links
from apps.core.theming.email import ON_THE_SITE

LINK = re.compile(r'<a\b[^<>]*?\shref="([^"]+)"[^<>]*>(.*?)</a>', re.DOTALL)
END_OF_LINE = re.compile(r"</(?:p|li)>|<[bh]r\b[^<>]*>")

NEWSLETTER_IS_EMPTY = _(
    "This newsletter has no text yet: write it before you send it or schedule it."
)


# ── Renderer ──────────────────────────────────────────────────────────────


def render_newsletter_body_html(newsletter, look=ON_THE_SITE):
    """
    Render a SentNewsletter's StreamField ``body`` to email-safe HTML.

    Every link and every image has its complete address, whichever block it is in.

    Parameters
    ----------
    newsletter : SentNewsletter
        The newsletter instance whose ``body`` StreamField to render.
    look : EmailLook
        The colours. An email has the ones of the site, ``look_of_site()``. The page of
        the letter, on the site, keeps its white paper.

    Returns
    -------
    str (marked safe)
        Inline-styled HTML ready for embedding in an email template.
    """
    parts = []
    for block in newsletter.body:
        renderer = _BLOCK_RENDERERS.get(block.block_type)
        if renderer:
            parts.append(renderer(block.value, look))
    return mark_safe(complete_links("\n".join(parts)))


def has_something_to_read(newsletter):
    """A text or a picture: lines and empty paragraphs are not enough."""
    html = render_newsletter_body_html(newsletter)
    return "<img" in html or bool(unescape(strip_tags(html)).strip())


def render_newsletter_body_text(newsletter):
    """
    Render a SentNewsletter's StreamField ``body`` to plain text.

    Used as the text/plain alternative in multipart emails.
    """
    parts = []
    for block in newsletter.body:
        renderer = _TEXT_RENDERERS.get(block.block_type)
        if renderer:
            parts.append(renderer(block.value))
    return "\n\n".join(parts)


# ── HTML block renderers ──────────────────────────────────────────────────


def _render_heading(value, look):
    return format_html(
        '<h2 style="font-family: {}; font-size: 22px; font-weight: 600; '
        'color: {}; margin: 24px 0 12px 0; line-height: 1.3;">{}</h2>',
        look.font,
        look.heading,
        value,
    )


def _render_text(value, look):
    # The HTML of Wagtail is safe and has no styles. An email has no stylesheet either, so its
    # links do not get the class that the template of the site gives them.
    # Without a colour here an email program paints the links in its blue.
    html = re.sub(r"<a\b", f'<a style="color: {look.link};"', expand_db_html(value.source))
    return (
        f'<div style="font-family: {look.font}; font-size: 16px; line-height: 1.6; '
        f'color: {look.text}; margin: 0 0 16px 0;">{html}</div>'
    )


def _render_image(value, look):
    image = value.get("image")
    if not image:
        return ""
    caption = value.get("caption", "")
    alt = value.get("alt_text", "") or caption or image.title
    # Use a rendition suitable for email (max 560px wide)
    try:
        rendition = image.get_rendition("width-560")
        src = rendition.url
    except Exception:
        return ""

    html = format_html(
        '<div style="text-align: center; margin: 16px 0;">'
        '<img src="{}" alt="{}" width="{}" '
        'style="max-width: 100%; height: auto; border-radius: 6px; display: block; margin: 0 auto;" />'
        "</div>",
        src,
        alt,
        rendition.width,
    )
    if caption:
        html += format_html(
            '<p style="text-align: center; font-size: 13px; color: {}; '
            'margin: 4px 0 16px 0;">{}</p>',
            look.muted,
            caption,
        )
    return html


def _render_button(value, look):
    text = value.get("text", "")
    url = value.get("url", "")
    style_choice = value.get("style", "primary")
    btn_style = look.button_style if style_choice == "primary" else look.second_button_style
    return format_html(
        '<div style="text-align: center; margin: 20px 0;">'
        '<a href="{}" style="{}">{}</a>'
        "</div>",
        url,
        btn_style,
        text,
    )


def _render_divider(value, look):
    return format_html(
        '<hr style="border: 0; border-top: 1px solid {}; margin: 24px 0;" />', look.line
    )


def _render_quote(value, look):
    text = value.get("text", "")
    attribution = value.get("attribution", "")
    html = format_html(
        '<blockquote style="border-left: 4px solid {}; padding: 12px 16px; '
        'margin: 16px 0; background-color: {};">'
        '<p style="font-style: italic; font-size: 16px; line-height: 1.6; '
        'color: {}; margin: 0;">{}</p>',
        look.accent,
        look.box,
        look.text,
        text,
    )
    if attribution:
        html += format_html(
            '<p style="font-size: 14px; color: {}; margin: 8px 0 0 0;">— {}</p>',
            look.muted,
            attribution,
        )
    html += "</blockquote>"
    return html


# ── Plain text block renderers ────────────────────────────────────────────


def _text_heading(value):
    return str(value).upper()


def _words_and_address(link):
    """``the rides (https://...)``: plain text has no other way to show where a link leads."""
    address, words = complete_address(link[1]).removeprefix("mailto:"), link[2]
    if address.startswith("#") or address == strip_tags(words):
        return words
    return f"{words} ({address})"


def _text_text(value):
    html = LINK.sub(_words_and_address, str(value))
    return unescape(strip_tags(END_OF_LINE.sub("\n", html))).strip()


def _text_image(value):
    caption = value.get("caption", "")
    alt = value.get("alt_text", "")
    return f"[{alt or caption or 'Image'}]"


def _text_button(value):
    text = value.get("text", "")
    url = value.get("url", "")
    return f"{text}: {complete_address(url)}"


def _text_divider(value):
    return "---"


def _text_quote(value):
    text = value.get("text", "")
    attribution = value.get("attribution", "")
    result = f'"{text}"'
    if attribution:
        result += f"\n— {attribution}"
    return result


# ── Registries ────────────────────────────────────────────────────────────

_BLOCK_RENDERERS = {
    "heading": _render_heading,
    "text": _render_text,
    "image": _render_image,
    "button": _render_button,
    "divider": _render_divider,
    "quote": _render_quote,
}

_TEXT_RENDERERS = {
    "heading": _text_heading,
    "text": _text_text,
    "image": _text_image,
    "button": _text_button,
    "divider": _text_divider,
    "quote": _text_quote,
}
