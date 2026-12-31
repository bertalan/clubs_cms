"""The filters of the lists: what they show, and how they say which one is active."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page

from apps.website.models import (
    EventDetailPage,
    EventsPage,
    NewsIndexPage,
    NewsletterPage,
    NewsPage,
    PartnerIndexPage,
    PartnerPage,
)
from apps.website.models.newsletter import NewsletterCategory
from apps.website.models.snippets import EventCategory, NewsCategory, PartnerCategory

pytestmark = pytest.mark.django_db


@pytest.fixture
def index():
    """A function that publishes a list with one page for each title."""

    def publish(list_model, page_model, category_model, pages):
        home = Page.objects.get(depth=2)
        index = home.add_child(instance=list_model(title="List", slug="filters"))
        for title, category, fields in pages:
            if category:
                category = category_model.objects.get_or_create(
                    name=category, slug=category.lower()
                )[0]
            index.add_child(instance=page_model(title=title, category=category, **fields))
        return index

    return publish


@pytest.fixture
def current(client):
    """A function that returns the links marked as current in a navigation."""

    def names(url, label, **params):
        response = client.get(url, params, HTTP_HOST="localhost")
        assert response.status_code == 200
        soup = BeautifulSoup(response.content, "html.parser")
        assert not soup.select('main [role="tab"], main [role="tablist"]')
        navigation = soup.select_one(f'[aria-label="{label}"]')
        assert navigation.name == "nav" or navigation["role"] == "navigation"
        marked = navigation.select('a[aria-current="page"]')
        # The style and the announcement never disagree.
        styled = navigation.select("a[data-active], a.btn-primary")
        assert marked == styled
        return [link.get_text(strip=True) for link in marked]

    return names


@pytest.fixture
def news(index):
    today = timezone.localdate()
    return index(NewsIndexPage, NewsPage, NewsCategory, [
        ("Tour of the lakes", "Tours", {"display_date": today}),
        ("New statute", "Club", {"display_date": today}),
        ("Happy birthday", None, {"display_date": today}),
    ])  # fmt: skip


@pytest.mark.parametrize("params, expected", [
    ({}, {"Tour of the lakes", "New statute", "Happy birthday"}),
    ({"category": "tours"}, {"Tour of the lakes"}),
    ({"category": "club"}, {"New statute"}),
    ({"category": "none"}, set()),
])
def test_category_of_the_news(client, news, params, expected):
    response = client.get(news.url, params, HTTP_HOST="localhost")

    html = response.content.decode()
    assert {page.title for page in response.context["news_pages"]} == expected
    for title in ("Tour of the lakes", "New statute", "Happy birthday"):
        assert (title in html) == (title in expected)


def test_the_active_filter_of_the_news_is_announced(news, current):
    assert current(news.url, "News filters") == ["All"]
    assert current(news.url, "News filters", category="tours") == ["Tours"]


def test_the_active_filter_of_the_partners_is_announced(index, current):
    partners = index(PartnerIndexPage, PartnerPage, PartnerCategory, [
        ("Garage", "Garages", {}), ("Hotel", "Hotels", {}),
    ])  # fmt: skip

    assert current(partners.url, "Partner filters") == ["All"]
    assert current(partners.url, "Partner filters", category="hotels") == ["Hotels"]


def test_the_active_filters_of_the_events_are_announced(index, current):
    events = index(EventsPage, EventDetailPage, EventCategory, [
        ("Rally", "Rallies", {"start_date": timezone.now() + timedelta(days=3)}),
    ])  # fmt: skip

    for show, period in [("upcoming", "Upcoming"), ("past", "Past"), ("else", "Upcoming")]:
        assert current(events.url, "Event period", show=show) == [period]
    assert current(events.url, "Event period") == ["Upcoming"]
    assert current(events.url, "Event filters") == ["All"]
    assert current(events.url, "Event filters", show="past", category="rallies") == ["Rallies"]


def test_the_active_filter_of_the_newsletters_is_announced(all_functions_on, current):
    home = Page.objects.get(depth=2)
    archive = home.add_child(instance=NewsletterPage(title="Letters", slug="letters"))
    NewsletterCategory.objects.create(name="Tours", slug="tours")

    assert current(archive.url, "Newsletter categories") == ["All"]
    assert current(archive.url, "Newsletter categories", category="tours") == ["Tours"]
