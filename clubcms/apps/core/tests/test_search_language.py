"""The site search answers in the language of the page, with each thing once."""

import pytest
from bs4 import BeautifulSoup
from django.utils.translation import override
from wagtail.models import Locale, PageViewRestriction

from apps.core.models import SearchPage
from apps.factories import (
    EventPageFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    PageFactory, PrivacyPageFactory,
    translate,
)
from apps.places.models import PlacePage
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


class PlacePageFactory(PageFactory):
    class Meta:
        model = PlacePage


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


def labels(soup):
    """The labels on each result: its kind and, if it is not the one of the page, its language."""
    return [
        [label.get_text(" ", strip=True) for label in result.select(".search-result__type")]
        for result in soup.select(".search-result")
    ]


def test_another_language_comes_after_every_kind_of_result(search, pages, switch):
    switch(federation_enabled=True)
    for number in range(20):
        event(f"Motoraduno {number} in English")
    event("Motoraduno", "Motoraduno in italiano")
    ExternalEventFactory(
        source_club=FederatedClubFactory(), event_name="Motoraduno of friends", is_approved=True
    )
    for number in range(10):
        PrivacyPageFactory(title=f"Motoraduno pagina {number}", parent=pages["it"].get_parent())

    found = search("it", "Motoraduno") + search("it", "Motoraduno", page=2)

    assert found[:2] == ["Motoraduno in italiano", "Motoraduno of friends"]
    assert all("pagina" in title for title in found[2:12])
    assert len(found) == 32 and all("in English" in title for title in found[12:])


def test_an_alias_is_not_a_second_thing(search):
    page = event("Motoraduno", "Motoraduno in italiano")
    alias = page.create_alias(update_slug="the-same")
    # The alias in the Italian pages still has the English text
    alias.copy_for_translation(Locale.objects.get(language_code="it"), alias=True)

    [result] = search("en", "Motoraduno", soup=True).select(".search-result__title a")
    assert result["href"] == page.url
    assert search("it", "Motoraduno") == ["Motoraduno in italiano"]


def test_an_alias_of_a_page_that_the_visitor_cannot_open_is_there(search):
    page = event("Motoraduno")
    page.create_alias(update_slug="open")
    PageViewRestriction.objects.create(page=page, restriction_type=PageViewRestriction.LOGIN)

    assert search("en", "Motoraduno") == ["Motoraduno"]


def test_the_english_text_among_the_italian_pages_says_so(search, pages):
    """Wagtail Localize puts an alias there until somebody translates the page."""
    page = event("A ride not yet translated")
    alias = page.copy_for_translation(Locale.objects.get(language_code="it"), alias=True)
    event("B ride", "Z ride in italiano")

    soup = search("it", "rid", soup=True)

    links = [link["href"] for link in soup.select(".search-result__title a")]
    assert links[1] == alias.url
    assert labels(soup) == [["📅 Evento"], ["📅 Evento", "English"]]
    assert labels(search("en", "not yet translated", soup=True)) == [["📅 Event"]]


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


def test_near_a_position_there_are_only_things_that_have_one(search, pages):
    """By distance, also before what is in the language of the page."""
    home = pages["en"].get_parent()
    event("Ride at 11 km", "Giro a 11 km", location_coordinates="45.56,9.19")
    PlacePageFactory(title="Garage at 6 km", parent=home, latitude="45.51", longitude="9.19")
    PlacePageFactory(title="Garage in Rome", parent=home, latitude="41.90", longitude="12.49")
    PlacePageFactory(title="Garage without a position", parent=home)
    PrivacyPageFactory(title="A page", parent=home)
    NewsPageFactory(title="A report", parent=home)

    assert search("it", near=MILAN) == ["Garage at 6 km", "Giro a 11 km"]
    assert search("it", near=MILAN, type="pages") == ["Garage at 6 km"]
    assert search("it", near=MILAN, type="events") == ["Giro a 11 km"]
    assert search("it", near=MILAN, type="news") == []
    assert search("it", "Garage", near=MILAN) == ["Garage at 6 km"]
    assert labels(search("it", "Garage", near=MILAN, soup=True)) == [["📄 Luogo", "English"]]


def test_each_result_says_what_it_is(search, pages):
    home = pages["en"].get_parent()
    event("Motoraduno 1")
    NewsPageFactory(title="Motoraduno 2", parent=home)
    PrivacyPageFactory(title="Motoraduno 3", parent=home)
    PlacePageFactory(title="Motoraduno 4", parent=home)

    kinds = {label for [label] in labels(search("en", "Motoraduno", soup=True))}

    assert kinds == {"📅 Event", "📄 News article", "📄 Page", "📄 Place"}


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
