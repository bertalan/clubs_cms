"""
A demo site says everything in the language of the page.

Some texts exist once for the whole site, such as the name of a category or the hours of the
club: the page shows the version of the demo data in its own language.
"""

from html import unescape
from io import StringIO

import pytest
from bs4 import BeautifulSoup
from django.core.management import call_command
from django.utils import translation
from django.utils.html import escape
from wagtail.models import Page
from wagtail.rich_text import RichText

from apps.core.demo import data_en, data_it
from apps.core.demo.photos import in_current_language
from apps.website.models import SentNewsletter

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


def test_the_names_of_the_categories_change_only_on_a_demo_site(settings):
    """They are common words: a club can have chosen one of them."""
    with translation.override("it"):
        settings.DEMO_SITE = True
        assert in_current_language("Technical") == "Tecnica"
        settings.DEMO_SITE = False
        assert in_current_language("Technical") == "Technical"


def test_what_the_staff_writes_stays(demo, client):
    from apps.website.models import EventCategory

    EventCategory.objects.filter(slug="touring").update(name="Sunday <b>rides</b>")

    assert escape("Sunday <b>rides</b>") in client.get("/it/eventi/").content.decode()
