"""
A demo site says everything in the language of the page.

Some texts exist once for the whole site, such as the hours of the club: the page shows the
version of the demo data in its own language. The others, such as the name of a category,
have a version for each language, as if the staff had translated them.
"""

from html import unescape
from io import StringIO

import pytest
from bs4 import BeautifulSoup
from django.core.management import call_command
from django.utils import translation
from wagtail.models import Page
from wagtail.rich_text import RichText

from apps.core.demo import data_en, data_it
from apps.places.models import RoutePage, RouteStop
from apps.website.models import (
    EventCategory,
    NewsCategory,
    PartnerCategory,
    SentNewsletter,
)

pytestmark = pytest.mark.django_db

DATA = {"en": data_en.DATA, "it": data_it.DATA}


def texts(language):
    """Every text of this kind, by the place that it has in the data."""
    data = DATA[language]
    found = {
        (table, number, field): row[field]
        for table, fields in {
            "categories": ["name"],
            "press_releases": ["title", "body"],
            "brand_assets": ["name", "description"],
            "federated_clubs": ["description"],
        }.items()
        for number, row in enumerate(data[table])
        for field in fields
    }
    for key in ("tagline", "description", "hours", "address"):
        found["site", key] = data["site_settings"][key]
    for row in data["pages"]:
        if row["page_type"] == "news":
            found["news", row["translation_key"]] = row["title"]
    return found


@pytest.fixture
def demo(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    call_command("build_demo_db", verbosity=0)
    call_command("load_demo", "--lang=en", "--primary", "--apply", stdout=StringIO())
    call_command("load_demo", "--lang=it", "--apply", stdout=StringIO())
    settings.DEMO_SITE = True


def shown(client, language):
    """What a visitor reads on all the public pages of the language, as one text."""
    answers = []
    for page in Page.objects.live().filter(locale__language_code=language, depth__gt=1):
        response = client.get(page.url)
        if response.status_code == 200:
            answers.append(unescape(response.content.decode()))
    # The lines of the address are apart on the page.
    return "\n".join(answers).replace("<br>", "\n").replace("\n\n", "\n")


@pytest.mark.parametrize("language, other", [("it", "en"), ("en", "it")])
def test_no_text_is_in_the_other_language(demo, client, language, other):
    pages = shown(client, language)

    ours, theirs = texts(language), texts(other)
    assert ours.keys() == theirs.keys()
    wrong = {key for key, text in theirs.items() if text != ours[key] and text in pages}
    assert wrong == set()
    # The texts are there. The last partner club waits for an approval.
    missing = {key for key, text in ours.items() if text[:60] not in pages}
    assert missing == {("federated_clubs", 2, "description")}


def test_a_newsletter_has_the_title_and_the_text_of_the_article(demo, client):
    [article] = [row for row in DATA["it"]["pages"] if row["slug"] == "avviamento-motori"]

    archive = client.get("/it/newsletter/")
    [letter] = [n for n in archive.context["newsletters"] if n.subject.startswith("Season Opener")]
    page = unescape(client.get(f"/it/newsletter/{letter.pk}/").content.decode())

    assert article["title"] in page
    assert article["fields"]["intro"] in page
    [button] = [link for link in BeautifulSoup(page, "html.parser").select("main a[style]")]
    assert button["href"].endswith("/it/news/avviamento-motori/")
    with translation.override("it"):
        assert button.get_text(strip=True) == translation.gettext("Read the full article")
        assert button.get_text(strip=True) != "Read the full article"


def test_a_newsletter_of_the_club_stays_as_it_was_sent(demo, client):
    """Its words are in one language, so its button opens the article in that language."""
    letter = SentNewsletter.objects.filter(subject__startswith="Season Opener").get()
    letter.subject = "What we wrote"
    letter.body = [
        ("text", RichText("<p>What we wrote</p>")),
        ("button", {"text": "Read", "url": "http://localhost/en/news/x/", "style": "primary"}),
    ]
    letter.save()

    page = BeautifulSoup(client.get(f"/it/newsletter/{letter.pk}/").content, "html.parser")

    [button] = page.select("main a[style]")
    assert (button.get_text(strip=True), button["href"]) == ("Read", "http://localhost/en/news/x/")


CATEGORIES = {"news": NewsCategory, "event": EventCategory, "partner": PartnerCategory}


def named():
    """The categories of the site: kind, slug and language, with the name and the key."""
    return {
        (kind, category.slug, category.locale.language_code): (
            category.name, category.translation_key
        )
        for kind, model in CATEGORIES.items()
        for category in model.objects.select_related("locale")
    }


def load_again():
    for language in ("en", "it"):
        call_command("load_demo", f"--lang={language}", "--apply", stdout=StringIO())


def test_each_category_has_its_name_in_every_language_of_the_demo(demo):
    found = named()

    for language, data in DATA.items():
        for row in data["categories"]:
            name, key = found.pop((row["cat_type"], row["slug"], language))
            assert name == row["name"]
            assert key == found.get((row["cat_type"], row["slug"], "it"), (None, key))[1]
    assert not found

    before = named()
    load_again()
    assert named() == before


def test_a_demo_of_before_gets_the_names_that_it_misses(demo):
    """It has the categories in its main language only, and maybe with another name."""
    complete = named()
    for model in CATEGORIES.values():
        model.objects.filter(locale__language_code="it").delete()
    EventCategory.objects.filter(slug="touring").update(name="Sunday rides")
    assert len(named()) * 2 == len(complete)

    load_again()

    touring = ("event", "touring", "en")
    assert named() == complete | {touring: ("Sunday rides", complete[touring][1])}


def test_the_pages_show_the_names_without_any_help_of_the_demo(demo, client, settings):
    """A club that has tried the demo finds the names in the panel, and can change them."""
    settings.DEMO_SITE = False
    EventCategory.objects.filter(slug="touring", locale__language_code="it").update(
        name="Giri <b>lunghi</b>"
    )

    def filters(address, kind):
        links = BeautifulSoup(client.get(address).content, "html.parser").select(
            f".page-{kind}__filter-link"
        )
        return {link.get_text(strip=True) for link in links[1:]}

    def names(language, cat_type):
        return {
            row["name"] for row in DATA[language]["categories"] if row["cat_type"] == cat_type
        }

    assert filters("/it/news/", "news-index") == names("it", "news")
    assert filters("/it/partner/", "partners") == names("it", "partner")
    assert filters("/en/events/", "events") == names("en", "event")
    assert filters("/it/eventi/", "events") == (
        names("it", "event") - {"Gita in moto"} | {"Giri <b>lunghi</b>"}
    )


def test_the_stops_of_a_route_are_in_the_language_of_its_page(demo):
    """A translated page starts as a copy, with the stops of the original."""
    for language, data in DATA.items():
        [slug] = {row["route_slug"] for row in data["route_stops"]}
        route = RoutePage.objects.get(slug=slug, locale__language_code=language)
        expected = [(row["place_slug"], row["note"]) for row in data["route_stops"]]

        # What the visitor reads, and what the staff finds in the panel
        for version in (route, route.get_latest_revision_as_object()):
            stops = version.route_stops.all()
            assert [(stop.place.slug, stop.note) for stop in stops] == expected
            assert {stop.place.locale_id for stop in stops} == {route.locale_id}
    load_again()
    assert RouteStop.objects.count() == sum(len(data["route_stops"]) for data in DATA.values())
