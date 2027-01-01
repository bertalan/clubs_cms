"""
The same place of the site in the other languages.

The menu and the links for search engines both read it here, so they agree.
"""

from django.db.models import Case, When
from django.urls import NoReverseMatch, reverse
from django.utils.translation import override
from wagtail.models import Locale, Page


def one_version_each(pages):
    """
    The keys of *pages* with one version of each thing, for a list in the language in use.

    Where that language is missing it is the version in the main language of the site or,
    without one, the oldest.
    """
    choice = Case(
        When(locale=Locale.get_active(), then=0), When(locale=Locale.get_default(), then=1), default=2
    )
    chosen = pages.order_by("translation_key", choice, "pk").distinct("translation_key")
    return list(chosen.values_list("pk", flat=True))


def _place(request, page):
    """
    The page that answers the request, and the route of it that does, if any.

    Wagtail knows both, also when the template does not name the page. *page* is for the
    answers that it has not routed, such as a preview.
    """
    match = request.resolver_match
    if match and match.url_name == "wagtail_serve":
        found = Page.route_for_request(request, match.args[0])
        if found:
            return found.page, getattr(request, "routable_resolver_match", None)
    return (page if isinstance(page, Page) else None), None


def _below(page, route):
    """What follows the address of the page: "register/"."""
    return page.reverse_subpage(route.url_name, route.args, route.kwargs) if route else ""


def _versions(page):
    """The address of the page in each language where it is published."""
    versions = page.get_translations(inclusive=True).live().select_related("locale")
    return {version.locale.language_code: version.url for version in versions if version.url}


def menu_addresses(request, page, languages):
    """
    Where the menu goes in each language: to the same place, with its filters.

    Without a translation it is the nearest parent that has one, or the home page.
    """
    query = "".join(request.get_full_path().partition("?")[1:])
    page, route = _place(request, page)
    addresses = {}
    if page:
        rest = _below(page, route) + query
        addresses = {language: url + rest for language, url in _versions(page).items()}
        for parent in page.get_ancestors().filter(depth__gt=1).order_by("-depth"):
            if all(language in addresses for language in languages):
                break
            addresses = {**_versions(parent), **addresses}
    elif request.resolver_match and request.resolver_match.url_name != "wagtail_serve":
        match = request.resolver_match
        for language in languages:
            with override(language):
                try:
                    url = reverse(match.view_name, args=match.args, kwargs=match.kwargs)
                except NoReverseMatch:
                    continue
            addresses[language] = url + query
    return {language: addresses.get(language, f"/{language}/") for language in languages}


def public_addresses(request, page):
    """
    The address of this place in each language, for the tags that leave the site.

    Filters stay out, and so does a route that reads something from the address: it can be
    the signature of a guest or the number of a registration. The page stands for it.
    """
    below = _public_part(request, page)
    return {language: url + below for language, url in _versions(page).items()}


def public_address(request, page):
    """The one in the language of the page."""
    return (page.url or "") + _public_part(request, page)


def _public_part(request, page):
    answering, route = _place(request, page)
    if route is None or answering.pk != page.pk or route.args or route.kwargs:
        return ""
    return _below(page, route)
