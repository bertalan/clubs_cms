"""Feed readers show the text written by members as text."""

from datetime import timedelta
from xml.etree import ElementTree

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.website.models import EventDetailPage, EventsPage, NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db

IMG = "<img src=x onerror=alert(1)>"


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def published(home):
    news = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    news.add_child(instance=NewsPage(title=IMG, slug="n", intro=f"R&B {IMG}"))
    events = home.add_child(instance=EventsPage(title="Events", slug="events"))
    events.add_child(
        instance=EventDetailPage(
            title=IMG,
            slug="e",
            intro=IMG,
            location_name=IMG,
            start_date=timezone.now() + timedelta(days=3),
        )
    )


@pytest.mark.parametrize("url", ["/feed/rss/", "/feed/events/rss/"])
def test_rss_readers_get_text_not_html(client, published, url):
    item = ElementTree.fromstring(client.get(url, follow=True).content).find("channel/item")

    for tag in ("title", "description"):
        assert "&lt;img src=x" in item.findtext(tag)
        assert "<" not in item.findtext(tag)


def test_atom_title_is_text_and_summary_is_escaped_html(client, published):
    atom = "{http://www.w3.org/2005/Atom}"
    root = ElementTree.fromstring(client.get("/feed/atom/", follow=True).content)
    entry = root.find(f"{atom}entry")

    # An Atom title without a type is plain text: escaping it would show entities.
    assert "type" not in entry.find(f"{atom}title").attrib
    assert entry.findtext(f"{atom}title") == IMG
    assert entry.find(f"{atom}summary").get("type") == "html"
    assert entry.findtext(f"{atom}summary").startswith("R&amp;B &lt;img")
