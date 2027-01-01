"""
Template tags for SEO: JSON-LD, Open Graph, Twitter Cards, hreflang,
canonical URL, breadcrumb schema, and feed discovery.

Load in templates with::

    {% load seo_tags %}
"""

from django import template
from django.conf import settings
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from wagtail.models import Page

from apps.core.languages import (
    menu_addresses,
    own_address,
    public_address,
    public_addresses,
    untranslated_page_of,
)
from apps.core.seo import (
    _get_site_settings,
    _json_ld_script,
    get_article_schema,
    get_breadcrumb_schema,
    get_contact_page_schema,
    get_event_schema,
    get_item_list_schema,
    get_og_tags,
    get_organization_schema,
    get_twitter_tags,
)
from apps.website.functions import switched_off_pages

register = template.Library()


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _page_class_name(page):
    """Return the lowercased class name of a page instance."""
    return page.__class__.__name__.lower() if page else ""


# ─────────────────────────────────────────────────────────────────────────────
# 1. json_ld_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def json_ld_tag(context):
    """
    Output the appropriate JSON-LD ``<script>`` block for the current page.

    Dispatches to the correct schema generator based on page type:
    - HomePage       -> Organization
    - NewsPage       -> Article
    - EventDetailPage -> Event
    - ContactPage    -> ContactPage
    - NewsIndexPage / EventsPage -> ItemList
    - Other pages    -> generic WebPage
    """
    request = context.get("request")
    page = context.get("self")
    if not page or not request:
        return ""

    site_settings = _get_site_settings(request)
    cls = _page_class_name(page)

    if cls == "homepage":
        data = get_organization_schema(site_settings, request)
    elif cls == "newspage":
        data = get_article_schema(page, request, site_settings)
    elif cls == "eventdetailpage":
        data = get_event_schema(page, request, site_settings)
    elif cls == "contactpage":
        data = get_contact_page_schema(page, request, site_settings)
    elif cls in ("newsindexpage", "eventspage"):
        # Try to get child items for the list schema
        items = []
        if cls == "newsindexpage":
            items = context.get("news_pages", context.get("news_items", []))
        elif cls == "eventspage":
            items = context.get("event_pages", context.get("events", []))
        data = get_item_list_schema(page, items, request)
    else:
        # Generic WebPage fallback
        data = {
            "@type": "WebPage",
            "name": page.title,
            "url": request.build_absolute_uri(own_address(page)),
        }
        desc = getattr(page, "search_description", "") or getattr(page, "intro", "")
        if desc:
            data["description"] = desc

    return _json_ld_script(data)


# ─────────────────────────────────────────────────────────────────────────────
# 2. og_tags_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def og_tags_tag(context):
    """
    Output Open Graph ``<meta>`` tags for the current page.
    """
    request = context.get("request")
    page = context.get("self")
    if not page or not request:
        return ""

    tags = get_og_tags(page, request)
    lines = []
    for prop, content in tags.items():
        escaped = str(content).replace('"', "&quot;")
        lines.append(f'<meta property="{prop}" content="{escaped}">')
    return mark_safe("\n".join(lines))


# ─────────────────────────────────────────────────────────────────────────────
# 3. twitter_tags_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def twitter_tags_tag(context):
    """
    Output Twitter Card ``<meta>`` tags for the current page.
    """
    request = context.get("request")
    page = context.get("self")
    if not page or not request:
        return ""

    tags = get_twitter_tags(page, request)
    lines = []
    for name, content in tags.items():
        escaped = str(content).replace('"', "&quot;")
        lines.append(f'<meta name="{name}" content="{escaped}">')
    return mark_safe("\n".join(lines))


# ─────────────────────────────────────────────────────────────────────────────
# 4. hreflang_tags_tag
# ─────────────────────────────────────────────────────────────────────────────


def _page_of_a_form(request, context):
    """
    The page of a route that is drawn without ``self``, such as the form of the newsletter.

    Not for a route that reads something from the address, such as a letter of the archive:
    the links would say that the archive is its translation.
    """
    route = getattr(request, "routable_resolver_match", None)
    page = context.get("page")
    if route and not route.args and not route.kwargs and isinstance(page, Page):
        return page
    return None


@register.simple_tag(takes_context=True)
def hreflang_tags_tag(context):
    """
    Output a ``<link rel="alternate" hreflang="...">`` tag for each language in which
    this place of the site is published.

    x-default is the page in the main language, as in the sitemap: see sitemaps.py.
    """
    request = context.get("request")
    if not request:
        return ""
    page = context.get("self") or _page_of_a_form(request, context)
    if not page:
        return ""

    addresses = public_addresses(request, page)
    main_language = settings.LANGUAGE_CODE.split("-")[0]
    if main_language in addresses:
        addresses["x-default"] = addresses[main_language]
    return mark_safe("\n".join(
        f'<link rel="alternate" hreflang="{language}" href="{request.build_absolute_uri(url)}">'
        for language, url in addresses.items()
    ))


# ─────────────────────────────────────────────────────────────────────────────
# 5. breadcrumb_json_ld_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def breadcrumb_json_ld_tag(context):
    """
    Output a JSON-LD BreadcrumbList ``<script>`` block by walking the
    page ancestors.
    """
    request = context.get("request")
    page = context.get("self")
    if not page or not request:
        return ""

    data = get_breadcrumb_schema(page, request)
    return _json_ld_script(data)


# ─────────────────────────────────────────────────────────────────────────────
# 6. canonical_url_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def canonical_url_tag(context):
    """
    Output a ``<link rel="canonical">`` tag for the current page.

    If ``SiteSettings.canonical_domain`` is set, uses that domain
    instead of the request host.
    """
    request = context.get("request")
    if not request:
        return ""
    page = context.get("self") or untranslated_page_of(request)
    if not page:
        return ""

    site_settings = _get_site_settings(request)
    canonical_domain = (
        getattr(site_settings, "canonical_domain", "") or ""
    ).rstrip("/")

    if canonical_domain:
        url = f"{canonical_domain}{public_address(request, page)}"
    else:
        url = request.build_absolute_uri(public_address(request, page))
    return mark_safe(f'<link rel="canonical" href="{url}">')


# ─────────────────────────────────────────────────────────────────────────────
# 7. feed_discovery_tag
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def feed_discovery_tag(context):
    """
    Output ``<link rel="alternate">`` tags for RSS and Atom feed discovery.
    """
    request = context.get("request")
    if not request:
        return ""

    site_settings = _get_site_settings(request)
    site_name = ""
    if site_settings:
        site_name = getattr(site_settings, "site_name", "") or "Club CMS"
    else:
        site_name = "Club CMS"

    news_rss = _("News (RSS)")
    news_atom = _("News (Atom)")
    events_rss = _("Events (RSS)")
    lines = [
        f'<link rel="alternate" type="application/rss+xml" title="{site_name} - {news_rss}" href="/feed/rss/">',
        f'<link rel="alternate" type="application/atom+xml" title="{site_name} - {news_atom}" href="/feed/atom/">',
        f'<link rel="alternate" type="application/rss+xml" title="{site_name} - {events_rss}" href="/feed/events/rss/">',
    ]
    return mark_safe("\n".join(lines))


# ─────────────────────────────────────────────────────────────────────────────
# 8. language_menu
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def language_menu(context):
    """
    The entries of the language menu: a list of (code, name, address).

    The languages are those that the site has in Wagtail or, on a new site, those of the
    settings. Each address is the same place in that language: see apps/core/languages.py.

    Usage::

        {% language_menu as languages %}
        {% for code, name, address in languages %}…{% endfor %}
    """
    from wagtail.models import Locale

    request = context.get("request")
    if not request:
        return []
    names = dict(settings.LANGUAGES)
    codes = list(
        Locale.objects.order_by("language_code").values_list("language_code", flat=True)
    ) or list(names)
    error = context.get("error_status")
    if error == 404:
        # The address leads nowhere, and the page must not say which part of it is known.
        addresses = {code: f"/{code}/" for code in codes}
    else:
        addresses = menu_addresses(request, context.get("self"), codes, refused=bool(error))
    return [(code, names.get(code, code), addresses[code]) for code in codes]


# ─────────────────────────────────────────────────────────────────────────────
# 9. localized_slugurl — locale-aware version of Wagtail's slugurl
# ─────────────────────────────────────────────────────────────────────────────


@register.simple_tag(takes_context=True)
def localized_slugurl(context, slug):
    """
    Find a page by slug and return its localized URL.

    Unlike Wagtail's built-in ``{% slugurl %}``, this applies ``.localized``
    so the resulting URL matches the active language. It is empty if the club has
    switched off the function of the page.

    Usage:
        {% localized_slugurl 'federazione' as fed_url %}
    """
    page = Page.objects.filter(slug=slug).live().first()
    if page and page.specific_class not in switched_off_pages(context.get("request")):
        return page.localized.url
    return ""
