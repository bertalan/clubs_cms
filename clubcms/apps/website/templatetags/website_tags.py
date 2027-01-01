"""
Custom template tags for the website app.
"""

from urllib.parse import unquote, urlsplit, urlunsplit

from django import template
from django.conf import settings
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import get_language, gettext
from wagtail.models import Locale, Page, Site

from apps.core.page_access import visible_pages
from apps.website.functions import FEDERATION, is_on, switched_off_pages

register = template.Library()


def _localized_internal_url(url):
    """
    Put the language of the current page in an address of this site, if a page is there.

    An address without language gets the one of the browser, and /diventa-socio/ becomes
    /en/diventa-socio/, which does not exist.
    """
    parts = urlsplit(url or "")
    if parts.scheme or parts.netloc or not parts.path.startswith("/"):
        return url
    if parts.path.split("/")[1] in dict(settings.LANGUAGES):
        return url
    language, path = get_language(), parts.path.strip("/")
    path = f"{path}/" if path else ""
    addresses = [
        root.root_path + unquote(path)
        for root in Site.get_site_root_paths()
        if root.language_code == language
    ]
    if not Page.objects.live().filter(url_path__in=addresses).exists():
        return url
    return urlunsplit(parts._replace(path=f"/{language}/{path}"))


def _without_default_port(host):
    return host.lower().removeprefix("www.").removesuffix(":80").removesuffix(":443")


def _is_this_site(parts, request):
    if not request or parts.scheme not in ("http", "https"):
        return False
    site = Site.find_for_request(request)
    hosts = {request.get_host(), site.hostname if site else ""}
    return _without_default_port(parts.netloc) in map(_without_default_port, hosts)


def _resolve_link(url, request):
    """The address of a link written by hand, and whether it leads to this site."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url, False
    if parts.scheme or parts.netloc:
        if not _is_this_site(parts, request):
            return url, False
        if parts.path.startswith("//"):  # without the domain it would be another site
            return url, True
        url = urlunsplit(("", "", parts.path or "/", parts.query, parts.fragment))
    return _localized_internal_url(url), True


@register.simple_tag(takes_context=True)
def link_href(context, url):
    """The address of a link written by hand (see links.py), in the current language."""
    return _resolve_link(url, context.get("request"))[0]


@register.simple_tag(takes_context=True)
def open_items(context, items):
    """
    The items of a menu, without the links to a function that the club has switched off.

    The ones below an item of the main menu are in its ``open_children``.
    """
    request = context.get("request")
    off = switched_off_pages(request)
    pages = Page.objects.exact_type(*off) if off else []
    closed_paths = tuple(urlsplit(page.url).path for page in pages if page.url)

    def is_open(item):
        if item.link_page:
            return item.link_page.specific_class not in off
        address, is_this_site = _resolve_link(item.link_url, request)
        return not is_this_site or not urlsplit(address).path.startswith(closed_paths)

    shown = []
    for item in items:
        children = item.children.all() if hasattr(item, "children") else []
        item.open_children = [child for child in children if is_open(child)]
        if item.open_children or is_open(item):
            shown.append(item)
    return shown


@register.simple_tag(takes_context=True)
def open_page(context, page):
    """The page that a button leads to, or nothing if its function is switched off."""
    if page and page.specific_class in switched_off_pages(context.get("request")):
        return None
    return page


@register.simple_tag(takes_context=True)
def category_name(context, category):
    """
    The name of the category of a page, in the language of the site.

    It reads all the names together, once for each page shown and not for each card.
    """
    if not category:
        return ""
    model, request = type(category), context.get("request")
    names = getattr(request, "_category_names", {})
    place = (model, get_language())
    if place not in names:
        names[place] = dict(
            model.objects.in_page_language().values_list("translation_key", "name")
        )
        if request:
            request._category_names = names
    return names[place].get(category.translation_key, category.name)


@register.simple_tag(takes_context=True)
def link_attrs(context, url):
    """The same, as attributes: a link to another site opens in a new tab."""
    address, is_this_site = _resolve_link(url, context.get("request"))
    if is_this_site:
        return format_html('href="{}"', address)
    return format_html('href="{}" target="_blank" rel="noopener noreferrer"', address)


@register.simple_tag
def block_attrs(settings, base_class=""):
    """
    Render HTML attributes from a BlockSettings value.

    Usage::

        {% block_attrs self.settings "block-cta" %}

    Output example::

        id="my-section" class="block-cta bg-primary pad-lg extra-class"
    """
    if not settings:
        if base_class:
            return mark_safe(f'class="{base_class}"')
        return mark_safe("")

    parts = []

    # id
    custom_id = settings.get("custom_id", "")
    if custom_id:
        # Sanitize: only allow alphanumeric, hyphens, underscores
        safe_id = "".join(c for c in custom_id if c.isalnum() or c in "-_")
        if safe_id:
            parts.append(f'id="{safe_id}"')

    # class
    classes = []
    if base_class:
        classes.append(base_class)
    bg = settings.get("background", "default")
    if bg and bg != "default":
        classes.append(f"bg-{bg}")
    pad = settings.get("padding", "md")
    if pad and pad != "md":
        classes.append(f"pad-{pad}")
    custom_class = settings.get("custom_class", "")
    if custom_class:
        # Sanitize: strip dangerous chars
        safe_class = " ".join(
            c for c in custom_class.split() if all(ch.isalnum() or ch in "-_" for ch in c)
        )
        if safe_class:
            classes.append(safe_class)
    if classes:
        parts.append(f'class="{" ".join(classes)}"')

    return mark_safe(" ".join(parts))


@register.filter
def translate_label(value):
    if not value:
        return value
    return gettext(value)


@register.filter
def localize_internal_url(value):
    return _localized_internal_url(value)


@register.simple_tag(takes_context=True, name="visible_pages")
def visible_pages_tag(context, pages):
    """Return the published pages of a queryset that the visitor could open."""
    return visible_pages(pages, context.get("request"))


@register.simple_tag(takes_context=True)
def event_pricing(context, event):
    """The price of the event for the visitor, the same one the registration charges."""
    from apps.events.utils import calculate_price

    request = context.get("request")
    return calculate_price(event, user=getattr(request, "user", None))


@register.simple_tag(takes_context=True)
def interest_of_the_partners(context, event):
    """How many people of the partner clubs are interested in the event, or None."""
    from apps.federation.interest import people_interested

    return people_interested(event) if is_on(FEDERATION, context.get("request")) else None


@register.simple_tag(takes_context=True)
def registration_state(context, event):
    """"open", "closed" or "later": see ``EventDetailPage.registration_state``."""
    return event.registration_state(context.get("request"))


@register.simple_tag(takes_context=True)
def upcoming_events(context, count=3, first=None):
    """
    Return up to `count` upcoming (future) events, ordered by start_date.

    ``first`` comes before the others, if it is one of the events of this list: in any
    language, but not over, nor hidden from the visitor.
    """
    from apps.website.models import EventDetailPage
    from wagtail.models import Locale

    try:
        locale = Locale.get_active()
    except (LookupError, Locale.DoesNotExist):
        locale = None

    qs = visible_pages(
        EventDetailPage.objects.filter(start_date__gte=timezone.now()),
        context.get("request"),
    )
    if locale:
        qs = qs.filter(locale=locale)
    events = list(qs.order_by("start_date")[:count])
    chosen = first and qs.filter(translation_key=first.translation_key).first()
    if chosen:
        events = [chosen, *(event for event in events if event != chosen)][:count]
    return events


@register.simple_tag(takes_context=True)
def homepage_partners(context, count=6):
    """Return up to `count` active partners marked for homepage display."""
    from apps.website.models import PartnerPage
    from apps.website.models.partners import without_expired
    from wagtail.models import Locale

    try:
        locale = Locale.get_active()
    except (LookupError, Locale.DoesNotExist):
        locale = None

    base_qs = without_expired(visible_pages(PartnerPage.objects.all(), context.get("request")))
    if locale:
        base_qs = base_qs.filter(locale=locale)

    qs = base_qs.filter(show_on_homepage=True).order_by("display_order", "title")[:count]
    results = list(qs)
    # Fallback: if none are flagged for homepage, show featured partners
    if not results:
        results = list(
            base_qs.filter(is_featured=True)
            .order_by("display_order", "title")[:count]
        )
    # Final fallback: show any active partners
    if not results:
        results = list(
            base_qs.order_by("display_order", "title")[:count]
        )
    return results


@register.inclusion_tag("includes/privacy_link.html", takes_context=True)
def privacy_link(context):
    """
    The link to the privacy page, for every form that collects personal data.

    Nothing while the club has no such page. test_privacy_links.py says which forms have it.
    """
    from apps.website.models import PrivacyPage

    request = context.get("request")
    page = PrivacyPage.for_visitor(request, Locale.get_active())
    return {"privacy_url": page.get_url(request) if page else ""}


@register.simple_tag
def partner_index_url():
    """Return the URL of the PartnerIndexPage, or '#' if not found."""
    from apps.website.models import PartnerIndexPage

    page = PartnerIndexPage.objects.live().first()
    if page:
        return page.localized.url
    return "#"


@register.simple_tag
def events_index_url():
    """Return the URL of the EventsPage in the active language, or "" if not found."""
    from wagtail.models import Locale

    from apps.website.models import EventsPage

    # Not page.localized: pages made by code can have nothing in common.
    pages = EventsPage.objects.live()
    page = pages.filter(locale=Locale.get_active()).first() or pages.first()
    return page.url if page else ""


@register.simple_tag(takes_context=True)
def events_area_url(context, route_name, *args):
    """Return the URL for an EventsAreaPage sub-page, empty if the site has no such page."""
    from apps.events.utils import events_area_url

    site = Site.find_for_request(context.get("request"))
    return events_area_url(route_name, args, default="", site=site)


@register.filter
def in_fours(iban):
    """An IBAN as people read it, in groups of four, however it was written."""
    compact = "".join(str(iban).split())
    return " ".join(compact[i : i + 4] for i in range(0, len(compact), 4))


@register.filter
def visible_name(user, viewer=None):
    """
    Name of ``user`` as ``viewer`` may see it (``ClubUser.get_visible_name``).

    Usage: ``{{ page.author|visible_name:request.user }}``. Never use
    ``get_full_name`` in public templates: it ignores the member's privacy
    choices.
    """
    if not user:
        return ""
    if hasattr(user, "get_visible_name"):
        return user.get_visible_name(viewer=viewer)
    return getattr(user, "username", "")


@register.filter
def position_for(upload, viewer):
    """Where a photo was taken, if ``viewer`` may know (``PhotoUpload.position_for``)."""
    return upload.position_for(viewer)
