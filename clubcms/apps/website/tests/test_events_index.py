"""The events index: search and filters together."""

from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.website.models import EventDetailPage, EventsPage
from apps.website.models.snippets import EventCategory

pytestmark = pytest.mark.django_db


@pytest.fixture
def index():
    home = Page.objects.get(depth=2)
    index = home.add_child(instance=EventsPage(title="Events", slug="ei-events"))
    rally = EventCategory.objects.create(name="Rally", slug="rally")
    for number, (title, category, tag) in enumerate([
        ("Raduno Alpi", rally, "alps"),
        ("Raduno Mare", None, "sea"),
        ("Cena Alpi", rally, "alps"),
    ]):
        event = index.add_child(instance=EventDetailPage(
            title=title, slug=f"ei-{number}", category=category,
            start_date=timezone.now() + timedelta(days=number + 1),
        ))
        event.tags.add(tag)
        event.save()
    return index


@pytest.mark.parametrize("params, expected", [
    ({"q": "Raduno"}, {"Raduno Alpi", "Raduno Mare"}),
    ({"q": "Raduno", "category": "rally"}, {"Raduno Alpi"}),
    ({"q": "Raduno", "tag": "sea"}, {"Raduno Mare"}),
    ({"q": "Raduno", "tag": "alps", "category": "rally"}, {"Raduno Alpi"}),
    ({"q": "Raduno", "category": "none"}, set()),
    ({"tag": "alps", "category": "rally"}, {"Raduno Alpi", "Cena Alpi"}),
])
def test_search_and_filters_together(client, index, params, expected):
    response = client.get(index.url, params)
    assert response.status_code == 200
    assert {event.title for event in response.context["event_pages"]} == expected
