"""The pages of the places say where they are, like the other pages."""

import pytest
from wagtail.models import Page

from apps.members.tests.test_breadcrumbs import trail_of
from apps.places.models import PlaceIndexPage, PlacePage, RoutePage

pytestmark = pytest.mark.django_db


def test_the_list_a_place_and_a_route(client):
    home = Page.objects.get(depth=2)
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places-x"))
    place = index.add_child(instance=PlacePage(title="Garage", slug="garage"))
    route = index.add_child(instance=RoutePage(title="Ride", slug="ride"))

    first = ("Home", "/en/", "1", None)
    assert trail_of(client.get(index.url)) == ([first, ("Places", None, "2", "page")], "Places")
    for page in (place, route):
        assert trail_of(client.get(page.url)) == (
            [first, ("Places", index.url, "2", None), (page.title, None, "3", "page")],
            page.title,
        )
