"""The site search answers in the language of the page, with each thing once."""

import pytest
from bs4 import BeautifulSoup
from django.utils.translation import override
from wagtail.models import Locale

from apps.core.models import SearchPage
from apps.factories import (
    EventPageFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    PageFactory,
    translate,
)
from apps.website.models import NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db

MILAN = {"lat": "45.46", "lng": "9.19"}


class SearchPageFactory(PageFactory):
    class Meta:
        model = SearchPage

    title = "Find"
    slug = "find"


class NewsPageFactory(PageFactory):
    class Meta:
        model = NewsPage


@pytest.fixture
def pages():
    """The search page in each language."""
    page = SearchPageFactory()
    return {"en": page, "it": translate(page, "it")}


@pytest.fixture
def search(client, pages):
    """Search in a language and return the titles, or the whole page."""

    def run(language, q="", soup=False, near=None, **params):
        address, data = pages[language].url, {"q": q, **params}
        if near:
            response = client.post(address, {**data, **near})
        else:
            response = client.get(address, data)
        assert response.status_code == 200
        answer = BeautifulSoup(response.content, "html.parser")
        if soup:
            return answer
        return [title.get_text(strip=True) for title in answer.select(".search-result__title")]

    return run


def event(title, italian=None, **fields):
    """An event in English and, with a second title, in Italian."""
    page = EventPageFactory(title=title, **fields)
    if italian:
        version = translate(page, "it")
        version.title = italian
        version.save_revision().publish()
    return page


@pytest.mark.parametrize(
    "q", ["ride", "Motoraduno"], ids=["short words, in the titles", "long words, in the index"]
)
def test_an_event_in_two_languages_comes_once(search, q):
    event("Motoraduno ride", "Motoraduno ride invernale")

    assert search("en", q) == ["Motoraduno ride"]
    assert search("it", q) == ["Motoraduno ride invernale"]


def test_a_word_of_the_other_version_finds_nothing(search):
    event("Winter meeting", "Raduno invernale")

    assert search("it", "Winter") == []
    assert search("it", "Raduno") == ["Raduno invernale"]


def test_the_count_and_the_pages_have_each_event_once(search):
    for number in range(30):
        event(f"Motoraduno {number}", f"Motoraduno {number} bis")

    soup = search("it", "Motoraduno", soup=True, type="events")

    assert soup.select_one(".search-results__count").get_text(strip=True).startswith("30 ")
    first = search("it", "Motoraduno", type="events")
    second = search("it", "Motoraduno", type="events", page=2)
    assert (len(first), len(second)) == (25, 5)
    assert len({*first, *second}) == 30


def test_what_exists_only_in_another_language_follows_with_its_language(search):
    event("A ride only in English")
    event("B ride", "Z ride in italiano")

    soup = search("it", "ride", soup=True)

    results = soup.select(".search-result")
    titles = [result.h2.get_text(strip=True) for result in results]
    assert titles == ["Z ride in italiano", "A ride only in English"]
    ours, other = results
    assert not ours.select("[lang]")
    label = other.select_one(".search-result__type--language")
    assert (label.get_text(strip=True), label["lang"]) == ("English", "en")
    assert other.h2["lang"] == "en"


def test_without_the_language_it_shows_the_main_one(search, pages):
    german_home = translate(pages["en"].get_parent(), "de")
    german = EventPageFactory(title="Motoraduno auf Deutsch", parent=german_home)
    english = translate(german, "en")
    english.title = "Motoraduno in English"
    english.save_revision().publish()

    assert search("it", "Motoraduno") == ["Motoraduno in English"]


def test_a_draft_does_not_hide_the_published_version(search):
    page = event("Motoraduno", "Motoraduno in italiano")
    page.get_translation(Locale.objects.get(language_code="it")).unpublish()

    assert search("it", "Motoraduno") == ["Motoraduno"]


def test_near_a_position(search):
    event("Near", "Vicino", location_coordinates="45.47,9.20")
    event("Far", "Lontano", location_coordinates="41.90,12.49")

    assert search("it", near=MILAN, type="events") == ["Vicino"]


def test_partner_events_have_no_language(search, switch):
    """They come from the other club once each, in the language that it chose."""
    switch(federation_enabled=True)
    ExternalEventFactory(
        source_club=FederatedClubFactory(), event_name="Motoraduno of friends", is_approved=True
    )

    for language in ("en", "it"):
        assert search(language, "Motoraduno") == ["Motoraduno of friends"]


def test_news_and_pages_have_their_own_list(search, pages):
    index = pages["en"].get_parent().add_child(
        instance=NewsIndexPage(title="Motoraduno news list", slug="news-list")
    )
    NewsPageFactory(title="Motoraduno report", slug="report", parent=index)
    event("Motoraduno")

    assert search("en", "Motoraduno", type="news") == ["Motoraduno report"]
    assert search("en", "Motoraduno", type="pages") == ["Motoraduno news list"]
    assert len(search("en", "Motoraduno")) == 3


def test_the_language_is_the_one_of_the_page_not_of_the_visitor(client, pages):
    event("Motoraduno", "Motoraduno in italiano")
    with override("en"):
        response = client.get(
            pages["it"].url, {"q": "Motoraduno"}, headers={"accept-language": "en"}
        )
    assert "Motoraduno in italiano" in response.content.decode()
