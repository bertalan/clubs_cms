"""
The addresses in the emails: complete, because an email has no page to start from.

The domain is always the one of the settings, so that the emails of the worker, which has no
request, and the ones that leave during a request have the same links.
"""

import re

from django.conf import settings

# A link or an image, in HTML where the text has no "<" of its own.
ADDRESS = re.compile(r'(<[a-zA-Z][^<>]*?\s(?:href|src)=")([^"]*)')


def complete_address(url):
    """``/en/news/`` with the domain of the site. The addresses that have one stay as they are."""
    site = settings.WAGTAILADMIN_BASE_URL.rstrip("/")
    if url.startswith("//"):
        return f"{site.partition('//')[0] or 'https:'}{url}"
    return f"{site}{url}" if url.startswith("/") else url


def complete_links(html):
    return ADDRESS.sub(lambda found: found[1] + complete_address(found[2]), html)
