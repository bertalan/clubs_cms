"""The search "Near me": the position stays out of the address and the database."""

import pytest
from bs4 import BeautifulSoup
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.core.tests import css_page
from apps.factories import ClubUserFactory, ExternalEventFactory, FederatedClubFactory

pytestmark = pytest.mark.django_db

THEMES = sorted(one.name for one in (css_page.CSS / "themes").iterdir() if one.is_dir())

HERE = {"lat": "45.695123", "lng": "9.686123"}


@pytest.fixture
def page(switch):
    switch(federation_enabled=True)
    home = Page.objects.get(depth=2)
    return home.add_child(instance=SearchPage(title="Search", slug="search-x"))


@pytest.fixture
def events():
    """Thirty rides in Bergamo, more than a page of results, and one in Rome."""
    club = FederatedClubFactory()
    for number in range(30):
        ExternalEventFactory(
            source_club=club, event_name=f"Ride {number}", is_approved=True,
            location_lat=45.69, location_lon=9.67,
        )  # fmt: skip
    ExternalEventFactory(
        source_club=club, event_name="Ride in Rome", is_approved=True,
        location_lat=41.9, location_lon=12.5,
    )  # fmt: skip


@pytest.fixture
def browser():
    return Client(enforce_csrf_checks=True)


def soup_of(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def sent_by(form, soup):
    """What the browser sends with a form, also from the fields that are elsewhere in the page."""
    others = soup.select(f"[name][form={form['id']}]") if form.get("id") else []
    inside = [field for field in form.select("[name]") if not field.get("form")]
    return {
        field["name"]: field.select_one("[selected]")["value"]
        if field.name == "select"
        else field.get("value", "")
        for field in [*inside, *others]
        if field.get("type") != "radio" or field.has_attr("checked")
    }


def fields_of(soup):
    """What the browser sends with the form of the position."""
    [form] = soup.select("#geo-form")
    return sent_by(form, soup)


def test_the_position_has_a_form_of_its_own(browser, page):
    soup = soup_of(browser.get(page.url))

    text, position = soup.select_one("#search-form"), soup.select_one("#geo-form")
    assert (text["method"], position["method"]) == ("get", "post")
    # What this form sends ends up in the address
    sent = [field["name"] for field in text.select("[name]") if not field.get("form")]
    assert sent == ["q"]
    assert set(fields_of(soup)) == {
        "csrfmiddlewaretoken", "lat", "lng", "radius", "q", "type", "per_page", "page",
    }  # fmt: skip


def test_the_pages_and_the_filters_keep_the_position(browser, page, events):
    sent = fields_of(soup_of(browser.get(page.url))) | HERE

    first = browser.post(page.url, sent | {"q": "Ride", "type": "events", "radius": "100"})
    soup = soup_of(first)
    assert (first.context["result_count"], len(first.context["results"])) == (30, 25)
    kept = fields_of(soup)
    expected = HERE | {"q": "Ride", "type": "events", "radius": "100", "per_page": "25", "page": ""}
    assert {name: kept[name] for name in expected} == expected
    # The script sends the other pages and filters with that form, not with the links
    links = [link["href"] for link in soup.select("a[href]")]
    assert "?q=Ride&type=events&per_page=25&page=2" in links
    for secret in ("45.69", "9.68", "lat=", "lng="):
        assert not [link for link in links if secret in link]

    second = browser.post(page.url, kept | {"page": "2"})
    assert (second.context["page_obj"].number, len(second.context["results"])) == (2, 5)
    assert len(browser.post(page.url, kept | {"per_page": "50"}).context["results"]) == 30
    assert browser.post(page.url, kept | {"type": "news"}).context["result_count"] == 0
    assert browser.post(page.url, kept | {"q": "Rome"}).context["result_count"] == 0


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", THEMES)
def test_the_keyboard_reaches_the_distance_and_shows_where_it_is(browser, page, theme, mode):
    controls = soup_of(browser.get(page.url)).select_one("#geo-controls")
    controls["class"].remove("search-geo__controls--hidden")
    controls.select("input")[1]["data-focus"] = ""
    styled = css_page.Page(theme, mode, f"<html><body>{controls}</body></html>")

    reached, focused = styled.soup.select("input")[:2]
    for radio in (reached, focused):
        assert styled.property(radio, "display") != "none"
    assert styled.focus_contrast(focused.parent) >= 3
    assert styled.property(reached.parent, "outline") is None


def test_the_distances_are_a_group_with_a_name(browser, page):
    soup = soup_of(browser.get(page.url))

    [group] = soup.select("[role=radiogroup]")
    assert len(group.select("input[type=radio]")) > 1
    assert "Radius" in soup.find(id=group["aria-labelledby"]).text
    assert not soup.select("label[for=geo-radius]")


def test_a_distance_waits_for_the_button(browser, page, events):
    """The arrow keys choose each distance on the way: none of them may open a page."""
    first = browser.post(page.url, fields_of(soup_of(browser.get(page.url))) | HERE)
    soup = soup_of(first)

    # Without a script this button sends the position with the distance
    [button] = soup.select("#geo-controls button[type=submit]")
    assert button["form"] == "geo-form"
    assert button.get_text(strip=True) == "Search"
    far = browser.post(page.url, fields_of(soup) | {"radius": "200"})
    assert far.context["radius"] == 200

    script = (css_page.CSS.parent / "js" / "geo-search.js").read_text()
    assert "radius" not in script
    # What is written in the box of the text goes along
    assert "geoForm.addEventListener('submit'" in script


def test_the_results_per_page_wait_for_the_button(browser, page, events):
    """The arrow keys change a closed list too: none of its numbers may open a page."""
    soup = soup_of(browser.get(page.url, {"q": "Ride", "type": "events", "page": "2"}))

    [button] = soup.select(".search-results__per-page button[type=submit]")
    assert button.get_text(strip=True) == "Search"
    form = button.find_parent("form")
    assert form["method"] == "get"
    sent = sent_by(form, soup)
    # From the first page again: with another number the second one starts elsewhere
    assert sent == {"q": "Ride", "type": "events", "per_page": "25"}
    more = browser.get(form["action"], sent | {"per_page": "50"})
    assert (more.context["page_obj"].number, len(more.context["results"])) == (1, 31)

    script = (css_page.CSS.parent / "js" / "geo-search.js").read_text()
    assert "'change'" not in script


def test_the_results_per_page_keep_the_position(browser, page, events):
    first = browser.post(page.url, fields_of(soup_of(browser.get(page.url))) | HERE)
    soup = soup_of(first)

    [button] = soup.select(".search-results__per-page button[type=submit]")
    assert button["form"] == "geo-form"
    # Only one field has this name, or the number of before would go along too
    assert len(soup.select("[name=per_page]")) == 1
    sent = fields_of(soup)
    assert sent["per_page"] == "25"
    more = browser.post(page.url, sent | {"per_page": "50"})
    assert more.context["geo_active"]
    assert (more.context["page_obj"].number, len(more.context["results"])) == (1, 30)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", THEMES)
def test_the_button_of_the_results_per_page_can_be_read(browser, page, theme, mode):
    header = soup_of(browser.get(page.url, {"q": "x"})).select_one(".search-results__header")
    styled = css_page.Page(theme, mode, f"<html><body>{header}</body></html>")

    [button] = styled.soup.select("button")
    assert styled.text_contrast(button)[0] >= 4.5


def test_only_one_distance_looks_chosen(browser, page, events):
    """The page drew the distance of the last search also after another was chosen."""
    first = browser.post(page.url, fields_of(soup_of(browser.get(page.url))) | HERE)
    controls = soup_of(first).select_one("#geo-controls")
    before, now = controls.select_one("input[checked]"), controls.select("input")[-1]
    assert before != now
    del before["checked"]
    now["checked"] = ""
    styled = css_page.Page("velocity", "light", f"<html><body>{controls}</body></html>")

    looks = [styled.property(one, "background") for one in styled.soup.select("label")]

    assert looks.count(looks[-1]) == 1


def test_a_position_in_the_address_is_not_used(browser, page, events):
    response = browser.get(page.url, HERE | {"q": "Ride", "radius": "10"})

    assert not response.context["geo_active"]
    assert response.context["result_count"] == 31
    assert "45.695" not in soup_of(response).select_one("div.page-search").decode()


def test_the_text_search_can_still_be_shared(browser, page, events):
    response = browser.get(page.url, {"q": "Ride", "type": "events", "page": "2"})

    assert len(response.context["results"]) == 6
    links = [link["href"] for link in soup_of(response).select("a[href]")]
    assert "?q=Ride&type=events&per_page=25&page=1" in links


def test_a_text_with_symbols_stays_whole_in_the_filters(browser, page):
    soup = soup_of(browser.get(page.url, {"q": "Tom & Jerry #1"}))

    links = [link["href"] for link in soup.select(".search-form__tabs a")]
    assert links[1] == "?q=Tom%20%26%20Jerry%20%231&type=events"


@pytest.mark.parametrize("logged_in", [False, True])
def test_the_position_is_not_saved(client, page, events, logged_in):
    if logged_in:
        client.force_login(ClubUserFactory())
    client.get(page.url)

    with CaptureQueriesContext(connection) as queries:
        assert client.post(page.url, HERE | {"radius": "50"}).context["geo_active"]

    written = [q["sql"] for q in queries if not q["sql"].lstrip().startswith("SELECT")]
    assert written == []
    assert "45.695" not in str(dict(client.session))
    assert "45.695" not in client.cookies.output()


def test_the_position_is_a_number_in_every_language(client, page, events):
    """In Italian it was written "45,695123", which the site could not read back."""
    response = client.post(page.url.replace("/en/", "/it/"), HERE)

    kept = fields_of(soup_of(response))
    assert (kept["lat"], kept["lng"]) == (HERE["lat"], HERE["lng"])


@pytest.mark.parametrize(
    "asked, shown", [("25", 25), ("50.0", 50), ("30", 50), ("nan", 50), ("", 50)]
)
def test_the_distance_is_one_of_the_choices_in_whole_kilometres(browser, page, asked, shown):
    """The page said "Within 50.0 km"."""
    sent = fields_of(soup_of(browser.get(page.url))) | HERE | {"q": "Ride", "radius": asked}
    soup = soup_of(browser.post(page.url, sent))

    assert " ".join(soup.select_one("#geo-status").get_text().split()) == f"Within {shown} km"
    [chosen] = soup.select("[name=radius][checked]")
    assert chosen["value"] == str(shown)
