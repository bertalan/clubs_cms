"""
Federation utility functions.

Key generation for federation access credentials and HTML sanitization
for external content received from partner clubs.
"""

import secrets

import nh3


def generate_public_key():
    """
    Generate a public API key for federation.

    Format: ``pk_`` + 24-byte URL-safe token (~32 chars).
    """
    return f"pk_{secrets.token_urlsafe(24)}"


def generate_secret_key():
    """
    Generate a secret API key for federation.

    Format: ``sk_`` + 48-byte URL-safe token (~64 chars).
    """
    return f"sk_{secrets.token_urlsafe(48)}"


# Allowlisted HTML tags and attributes for external content sanitisation.
_ALLOWED_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "code", "dd", "div", "dl", "dt",
    "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "li", "ol", "p",
    "pre", "small", "span", "strong", "sub", "sup", "table", "tbody", "td",
    "th", "thead", "tr", "u", "ul",
}

_ALLOWED_ATTRIBUTES = {
    "*": set(),  # nh3 would allow "lang" and "title" everywhere.
    "a": {"href", "title", "rel", "target"},
    "abbr": {"title"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}

_ALLOWED_PROTOCOLS = {"http", "https", "mailto"}

# Characters read from a text of a partner, about 3,000 words: the filter is slow on very long ones.
MAX_HTML = 20_000


def sanitize_html(html_string):
    """
    Sanitise external HTML using ``nh3`` with an explicit allowlist.

    Only safe structural and text-formatting tags are preserved.
    All event-handler attributes, ``javascript:`` URIs, ``<script>``,
    ``<style>``, ``<iframe>``, ``<svg>``, ``<math>``, ``<img>``,
    ``<object>``, ``<embed>``, ``<form>`` and similar are stripped.
    Of a longer text only the first ``MAX_HTML`` characters are kept; the
    filter closes the tags left open.

    Parameters
    ----------
    html_string : str
        Raw HTML from an external source (partner club).

    Returns
    -------
    str
        Sanitised HTML safe to render in templates with ``|safe``.
    """
    if not html_string:
        return ""

    return nh3.clean(
        html_string[:MAX_HTML],
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_PROTOCOLS,
        link_rel=None,  # The "rel" of the partner is kept.
    ).strip()


def web_address(url):
    """
    Return a partner's link, or "" if it is not http(s): ``javascript:`` runs on click. The
    database refuses some of the characters that do not print.
    """
    url = str(url or "").strip()
    good = url.isprintable() and url.lower().startswith(("http://", "https://"))
    return url if good else ""
