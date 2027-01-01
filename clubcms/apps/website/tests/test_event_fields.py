"""What the staff write about an event in the admin is on the site."""

import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page, Site

from apps.factories import EventPageFactory, translate
from apps.website.models import EventDetailPage, HomePage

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


def test_the_difficulty_is_beside_the_event(details):
    found = details(EventPageFactory(difficulty_level="hard", meeting_point="Lake"))

    assert found["Difficulty"] == "Hard"
    assert list(found).index("Difficulty") == list(found).index("Meeting point") + 1
    assert "Difficulty" not in details(EventPageFactory())


def test_a_translation_shows_the_difficulty_of_the_original(details):
    """The copy in the translation is old until the staff update it."""
    event = EventPageFactory(difficulty_level="easy")
    translation = translate(event, "de")
    EventDetailPage.objects.filter(pk=event.pk).update(difficulty_level="expert")

    assert "Experte" in details(translation, "de").values()


# ── The event that the home page puts first ───────────────────────────────


@pytest.fixture()
def home():
    page = Page.get_first_root_node().add_child(
        instance=HomePage(title="Home", slug="the-home", hero_title="Ride")
    )
    Site.objects.update(root_page=page)
    Site.clear_site_root_paths_cache()
    return page


@pytest.fixture()
def cards(client, home):
    """A function that returns the title of each event of the home page, and what is above it."""

    def read(featured=None, language="en"):
        HomePage.objects.update(featured_event=featured)
        response = client.get(f"/{language}/")
        assert response.status_code == 200
        return [
            (card.h3.get_text(strip=True), " ".join(card.select_one("p").get_text().split()))
            for card in BeautifulSoup(response.content, "html.parser").select(".home-events__card")
        ]

    return read


def ride(home, title, days, **fields):
    start = timezone.now() + timezone.timedelta(days=days)
    return EventPageFactory(parent=home, title=title, start_date=start, **fields)


def test_the_featured_event_is_the_first_of_the_home_page(cards, home):
    for number in (1, 2, 3):
        ride(home, f"Ride {number}", days=number)
    rally = ride(home, "Rally", days=60)

    assert [title for title, _above in cards()] == ["Ride 1", "Ride 2", "Ride 3"]

    (title, above), *others = cards(featured=rally)
    assert title == "Rally"
    assert above.startswith("Featured event")
    assert [name for name, _above in others] == ["Ride 1", "Ride 2"]
    assert not [line for _name, line in others if "Featured" in line]


def test_a_featured_event_that_is_already_there_is_there_once(cards, home):
    first, second = ride(home, "Ride 1", days=1), ride(home, "Ride 2", days=2)

    assert [title for title, _above in cards(featured=second)] == ["Ride 2", "Ride 1"]
    assert [title for title, _above in cards(featured=first)] == ["Ride 1", "Ride 2"]


@pytest.mark.parametrize("why", ["it is over", "it is a draft", "it is not an event"])
def test_some_pages_cannot_be_the_featured_event(cards, home, why):
    ride(home, "Ride 1", days=1)
    chosen = {
        "it is over": lambda: ride(home, "Old", days=-3),
        "it is a draft": lambda: ride(home, "Draft", days=3, live=False),
        "it is not an event": lambda: home,
    }[why]()

    [(title, above)] = cards(featured=chosen)
    assert title == "Ride 1" and "Featured" not in above


def test_each_language_has_its_page_of_the_featured_event(cards, home):
    ride(home, "Ride 1", days=1)
    rally = ride(home, "Rally", days=60)
    german = translate(rally, "de")
    german.title = "Treffen"
    german.save_revision().publish()

    # The home page in German can still have the event of the original.
    assert cards(featured=rally, language="de")[0][0] == "Treffen"
