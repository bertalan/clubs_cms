"""
A page that is not translated, for who picked a language that it does not have.

``/de/it/ride/`` is ``/it/ride/`` with the menu, the buttons and the forms in German. Nothing
is written in the database, and when the German page exists the address leads to it.
"""

from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import get_language
from wagtail.views import serve

from apps.core.languages import keep_menu_in, menu_addresses, route_of, versions


def untranslated_page(request, written_in, path):
    """Wagtail serves the page, so who can read it is decided as at its own address."""
    language = get_language()
    found = route_of(request)
    # A language that the site does not have would give the page of the main one.
    if found is None or found.page.locale.language_code != written_in:
        raise Http404
    if request.method in ("GET", "HEAD") and language in versions(found.page):
        return redirect(menu_addresses(request, found.page, [language])[language])

    keep_menu_in(language, found.page)
    response = serve(request, path)
    response["X-Robots-Tag"] = "noindex"  # search engines have the original
    return response
