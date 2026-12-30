"""
Custom template tags for the website app.
"""

from urllib.parse import urlsplit, urlunsplit

from django import template
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.translation import get_language, gettext, override

from apps.core.page_access import visible_pages

register = template.Library()


_INTERNAL_ROUTE_MAP = {
    "account/profile/": "account:profile",
    "account/card/": "account:card",
    "account/notifications/": "account:notifications",
    "account/aid/": "account:aid",
}


def _normalize_internal_path(path: str) -> str:
    normalized = path.lstrip("/")
    parts = normalized.split("/", 1)
    if parts and parts[0] in {"it", "en", "de", "fr", "es"}:
        normalized = parts[1] if len(parts) > 1 else ""
    if normalized and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def _localized_internal_url(url: str) -> str:
    if not url:
        return url

    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path.startswith("/"):
        return url

    # Reject path-traversal and double-slash tricks
    if ".." in parts.path or "//" in parts.path:
        return url

    route_name = _INTERNAL_ROUTE_MAP.get(_normalize_internal_path(parts.path))
    if not route_name:
        return url

    try:
        with override(get_language() or "en"):
            localized = reverse(route_name)
    except NoReverseMatch:
        return url

    return urlunsplit(("", "", localized, parts.query, parts.fragment))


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
def upcoming_events(context, count=3):
    """Return up to `count` upcoming (future) events, ordered by start_date."""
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
    return list(qs.order_by("start_date")[:count])


@register.simple_tag(takes_context=True)
def homepage_partners(context, count=6):
    """Return up to `count` active partners marked for homepage display."""
    from apps.website.models import PartnerPage
    from wagtail.models import Locale

    try:
        locale = Locale.get_active()
    except (LookupError, Locale.DoesNotExist):
        locale = None

    base_qs = visible_pages(PartnerPage.objects.all(), context.get("request"))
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
    """Return the URL of the EventsPage, or '#' if not found."""
    from apps.website.models import EventsPage

    page = EventsPage.objects.live().first()
    if page:
        return page.localized.url
    return "#"


@register.simple_tag
def events_area_url(route_name, *args):
    """Return the URL for an EventsAreaPage routable sub-page."""
    from apps.website.models.pages import EventsAreaPage

    page = EventsAreaPage.objects.live().first()
    if not page:
        return "#"
    str_args = [str(a) for a in args] if args else None
    return page.url + page.reverse_subpage(route_name, args=str_args)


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
