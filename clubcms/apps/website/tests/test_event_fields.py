"""What the staff write about an event in the admin is on the site."""

import pytest
from bs4 import BeautifulSoup

from apps.factories import EventPageFactory

pytestmark = pytest.mark.django_db


@pytest.fixture()
def details(client):
    """A function that returns the details beside an event, by name."""

    def read(event, language="en"):
        response = client.get(event.url, headers={"accept-language": language})
        assert response.status_code == 200
        items = BeautifulSoup(response.content, "html.parser").select(
            ".page-event-detail__info-item"
        )
        found = {}
        for item in items:
            name, value = item.select(
                ".page-event-detail__info-label, .page-event-detail__info-value"
            )[:2]
            assert value["aria-labelledby"] == name["id"]
            found[" ".join(name.get_text().split())] = " ".join(value.get_text().split())
        return found

    return read


def test_the_meeting_point_is_beside_the_event(details):
    event = EventPageFactory(location_name="Lake", meeting_point="Car park <north>, 8:30")

    found = details(event)

    assert found["Meeting point"] == "Car park <north>, 8:30"
    assert list(found).index("Meeting point") == list(found).index("Location") + 1


def test_without_a_meeting_point_there_is_no_empty_line(details):
    assert "Meeting point" not in details(EventPageFactory())
