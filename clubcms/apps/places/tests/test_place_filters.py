"""The filters above the list of the places look like buttons, in every theme."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Page

from apps.places.models import PlaceIndexPage

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("query, chosen", [("", "All"), ("?type=restaurant", "Restaurant")])
def test_the_chosen_filter_is_full_and_the_others_have_a_border(client, query, chosen):
    index = Page.objects.get(depth=2).add_child(
        instance=PlaceIndexPage(title="Places", slug="places")
    )
    page = BeautifulSoup(client.get(index.url + query).content, "html.parser")

    filters = page.select(".page-places__filters a")

    look = {link.get_text(strip=True): link["class"] for link in filters}
    current = [link.get_text(strip=True) for link in filters if link.get("aria-current")]
    assert current == [chosen]
    assert [name for name, classes in look.items() if "btn-primary" in classes] == [chosen]
    assert sum("btn-outline" in classes for classes in look.values()) == len(filters) - 1
