"""
RSS and Atom feeds for news articles and upcoming events.

Feeds:
- LatestNewsFeed       -- RSS 2.0 feed of the 20 most recent news articles
- LatestNewsAtomFeed   -- Atom 1.0 version of the news feed
- UpcomingEventsFeed   -- RSS 2.0 feed of the next 20 upcoming events
"""

from datetime import datetime, time, timezone as dt_tz

from django.contrib.syndication.views import Feed
from django.db.models import prefetch_related_objects
from django.http import HttpResponse
from django.utils import timezone
from django.utils.feedgenerator import Atom1Feed
from django.utils.formats import date_format
from django.utils.html import escape
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from apps.core.hidden_addresses import spell


def _site_name():
    """Return the club name from SiteSettings or fall back to WAGTAIL_SITE_NAME."""
    try:
        from wagtail.models import Site as WagtailSite

        from apps.website.models import SiteSettings

        ws = WagtailSite.objects.filter(is_default_site=True).first()
        if ws:
            ss = SiteSettings.for_site(ws)
            if ss and ss.site_name:
                return ss.site_name
    except Exception:
        pass
    from django.conf import settings as django_settings

    return getattr(django_settings, "WAGTAIL_SITE_NAME", "Club CMS")


def _with_category_names(items):
    """
    Read the category of all the items together, each in the language of its item.

    A feed can have items in several languages.
    """
    items = list(items)
    prefetch_related_objects(items, "category")
    used = [item for item in items if item.category]
    if used:
        versions = type(used[0].category).objects.filter(
            translation_key__in={item.category.translation_key for item in used}
        )
        names = {(row.translation_key, row.locale_id): row.name for row in versions}
        for item in used:
            place = (item.category.translation_key, item.locale_id)
            item.category_name = names.get(place, item.category.name)
    return items


def _text(text):
    """What staff and members write: no HTML of theirs, and no email address to collect."""
    return escape(spell(text))


class BrowsableFeed(Feed):
    """
    Feed base class that serves application/xml so browsers render inline.

    Readers show titles and descriptions as HTML, and members write them:
    subclasses return them escaped.
    """

    def __call__(self, request, *args, **kwargs):
        response = super().__call__(request, *args, **kwargs)
        response["Content-Type"] = "application/xml; charset=utf-8"
        return response


# ─────────────────────────────────────────────────────────────────────────────
# News feeds
# ─────────────────────────────────────────────────────────────────────────────


class LatestNewsFeed(BrowsableFeed):
    """RSS 2.0 feed of the latest 20 news articles."""

    def title(self):
        return f"{_site_name()} - {_('News')}"

    def description(self):
        return str(_("Latest news and articles"))

    def link(self):
        try:
            from apps.website.models.pages import NewsIndexPage

            index = NewsIndexPage.objects.live().first()
            if index:
                return index.url
        except Exception:
            pass
        return "/"

    def items(self):
        try:
            from apps.website.models.pages import NewsPage

            return _with_category_names(
                NewsPage.objects.live()
                .public()
                .order_by("-display_date", "-first_published_at")[:20]
            )
        except Exception:
            return []

    def item_title(self, item):
        return _text(item.title)

    def item_description(self, item):
        return _text(getattr(item, "intro", "") or getattr(item, "search_description", ""))

    def item_pubdate(self, item):
        display_date = getattr(item, "display_date", None)
        if display_date:
            # display_date is a DateField; convert to datetime for the feed
            if isinstance(display_date, datetime):
                return display_date
            return datetime.combine(display_date, time.min, tzinfo=dt_tz.utc)
        return getattr(item, "first_published_at", None)

    def item_link(self, item):
        return item.url

    def item_author_name(self, item):
        return item.author.get_visible_name() if item.author else ""

    def item_categories(self, item):
        categories = []
        category = getattr(item, "category", None)
        if category:
            categories.append(item.category_name)
        try:
            for tag in item.tags.all():
                categories.append(tag.name)
        except Exception:
            pass
        return categories


class LatestNewsAtomFeed(LatestNewsFeed):
    """Atom 1.0 version of the news feed."""

    feed_type = Atom1Feed

    def subtitle(self):
        return str(_("Latest news and articles"))

    def item_title(self, item):
        # Atom titles are plain text, not HTML
        return item.title


# ─────────────────────────────────────────────────────────────────────────────
# Events feed
# ─────────────────────────────────────────────────────────────────────────────


class UpcomingEventsFeed(BrowsableFeed):
    """RSS 2.0 feed of the next 20 upcoming events."""

    def title(self):
        return f"{_site_name()} - {_('Upcoming Events')}"

    def description(self):
        return str(_("Upcoming events and activities"))

    def link(self):
        try:
            from apps.website.models.pages import EventsPage

            index = EventsPage.objects.live().first()
            if index:
                return index.url
        except Exception:
            pass
        return "/"

    def items(self):
        try:
            from apps.events.utils import one_per_event
            from apps.website.models.pages import EventDetailPage

            now = timezone.now()
            events = (
                EventDetailPage.objects.live()
                .public()
                .filter(start_date__gte=now)
                .order_by("start_date")
            )
            return _with_category_names(one_per_event(events, get_language())[:20])
        except Exception:
            return []

    def item_title(self, item):
        return _text(item.title)

    def item_description(self, item):
        parts = []
        intro = getattr(item, "intro", "")
        if intro:
            parts.append(intro)
        location = getattr(item, "location_name", "")
        if location:
            parts.append(f"{_('Location:')} {location}")
        start = getattr(item, "start_date", None)
        if start:
            moment = date_format(timezone.localtime(start), "DATETIME_FORMAT")
            parts.append(_("Date: %(date)s") % {"date": moment})
        return _text(" | ".join(parts))

    def item_pubdate(self, item):
        return getattr(item, "first_published_at", None)

    def item_link(self, item):
        return item.url

    def item_categories(self, item):
        categories = []
        category = getattr(item, "category", None)
        if category:
            categories.append(item.category_name)
        try:
            for tag in item.tags.all():
                categories.append(tag.name)
        except Exception:
            pass
        return categories
