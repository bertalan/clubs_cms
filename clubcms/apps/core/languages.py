"""
The same place of the site in the other languages.

The menu and the links for search engines both read it here, so they agree.
"""

from urllib.parse import urlsplit, urlunsplit

from django.db.models import Case, When
from django.db.models.functions import Coalesce
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override
from wagtail.models import Locale, Page

# The name of the address of a page that is not translated: see views_languages.py.
UNTRANSLATED = "untranslated_page"

# Whole sentences: inside one, the name of a language is not written the same everywhere.
READING_IN = {
    "en": _("You are reading it in English."),
    "it": _("You are reading it in Italian."),
    "de": _("You are reading it in German."),
    "fr": _("You are reading it in French."),
    "es": _("You are reading it in Spanish."),
}


def _of_the_text(field):
    """*field* of the page that has the text: an alias shows another one, maybe an alias too."""
    return Coalesce(f"alias_of__alias_of__{field}", f"alias_of__{field}", field)


def one_version_each(pages):
    """
    One version of each thing in *pages*, for a list in the language in use.

    Where that language is missing it is the version in the main language of the site or,
    without one, the oldest. An alias and its page are the same thing. ``written_in`` is the
    locale of the text, which for an alias can differ from the one of its place.
    """

    def ours_first(field):
        return Case(
            When(**{field: Locale.get_active().pk}, then=0),
            When(**{field: Locale.get_default().pk}, then=1),
            default=2,
        )

    chosen = (
        pages.annotate(
            thing=_of_the_text("translation_key"), written_in=_of_the_text("locale_id")
        )
        .order_by(
            "thing",
            ours_first("written_in"),
            ours_first("locale_id"),
            "pk",
        )
        .distinct("thing")
        .values_list("pk", "thing")
    )
    # A list of keys: the text search accepts only filters on indexed fields.
    found = pages.model.objects.filter(pk__in=[pk for pk, thing in chosen])
    return found.annotate(written_in=_of_the_text("locale_id"))


def language_of_text(request, page):
    """The code of the language of the text: for an alias, the one of the page that it shows."""
    if not hasattr(request, "_language_codes"):
        request._language_codes = dict(Locale.objects.values_list("pk", "language_code"))
    while getattr(page, "alias_of_id", None):  # a plan or a category has none
        page = page.alias_of
    return request._language_codes[page.locale_id]


def route_of(request):
    """
    The page that answers the request with its arguments, as Wagtail finds it, or None.

    Also before the view runs, for the page that refuses a form: Wagtail keeps what it found.
    """
    match = request.resolver_match
    if match and match.url_name == "wagtail_serve":
        return Page.route_for_request(request, match.args[0])
    if match and match.url_name == UNTRANSLATED:
        written_in, path = match.args
        with override(written_in):
            return Page.route_for_request(request, path)
    return None


def untranslated_page_of(request):
    """The page that the request shows with the menu in a language that it does not have."""
    match = request.resolver_match
    found = route_of(request) if match and match.url_name == UNTRANSLATED else None
    return found.page if found else None


def _place(request, page):
    """
    The page that answers the request, and the route of it that does, if any.

    Wagtail knows both, also when the template does not name the page. *page* is for the
    answers that it has not routed, such as a preview.
    """
    found = route_of(request)
    if found:
        return found.page, getattr(request, "routable_resolver_match", None)
    return (page if isinstance(page, Page) else None), None


def _below(page, route):
    """What follows the address of the page: "register/"."""
    return page.reverse_subpage(route.url_name, route.args, route.kwargs) if route else ""


def versions(page):
    """The address of the page in each language where it is published."""
    pages = page.get_translations(inclusive=True).live().select_related("locale")
    return {version.locale.language_code: version.url for version in pages if version.url}


def own_address(page):
    """The address of the page in its language, also while ``keep_menu_in`` shows another."""
    return getattr(page, "address_in_its_language", None) or page.url or ""


def _with_menu_in(language, address):
    """Where the page at *address* opens with the menu in *language*: see views_languages.py."""
    parts = urlsplit(address)
    return urlunsplit(parts._replace(path=f"/{language}{parts.path}"))


def keep_menu_in(language, page):
    """
    The links of *page* to itself, such as the ones of its forms, keep the menu in *language*.

    Only for this object, which lasts as long as the request.
    """
    page.address_in_its_language = page.url
    own_parts = page.get_url_parts

    def get_url_parts(request=None):
        site, root, path = own_parts(request)
        return site, root, _with_menu_in(language, path)

    page.get_url_parts = get_url_parts


def address_in(language, page):
    """The complete address of *page* with the menu in *language*, for an email."""
    parts = type(page).get_url_parts(page)  # its own, also after ``keep_menu_in``
    if not parts:
        return ""
    address = f"{parts[1]}{parts[2]}"
    own = language == page.locale.language_code
    return address if own else _with_menu_in(language, address)


def menu_addresses(request, page, languages, refused=False):
    """
    Where the menu goes in each language: to the same place, with its filters.

    Without a translation it is the page itself, with the menu in that language.

    A route that has refused the request can be one that only takes forms, where a link shows
    nothing: then it is the page of the route and, for a form outside Wagtail, the home page.
    """
    query = "".join(request.get_full_path().partition("?")[1:])
    page, route = _place(request, page)
    match = request.resolver_match
    addresses = {}
    if page and page.live:  # the preview of a draft has no address to open
        rest = "" if refused else _below(page, route) + query
        addresses = {language: _with_menu_in(language, own_address(page)) for language in languages}
        addresses = {language: url + rest for language, url in (addresses | versions(page)).items()}
    elif (
        not page
        and match
        and match.url_name not in ("wagtail_serve", UNTRANSLATED)
        and not (refused and request.method == "POST")
    ):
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
    return {language: url + below for language, url in versions(page).items()}


def public_address(request, page):
    """The one in the language of the page."""
    return own_address(page) + _public_part(request, page)


def _public_part(request, page):
    answering, route = _place(request, page)
    if route is None or answering.pk != page.pk or route.args or route.kwargs:
        return ""
    return _below(page, route)
