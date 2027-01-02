"""The page half of the text editor: what the script finds, and what is there without it."""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.urls import reverse
from django.utils import translation
from wagtail.models import Page

from apps.core.models import ContributionsPage
from apps.website.models import EventsPage, NewsIndexPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

SCRIPT = Path(settings.BASE_DIR) / "static/js/text-editor.js"
KINDS = ["story", "news", "event"]


@pytest.fixture
def contributions(client, active_member):
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=ContributionsPage(title="C", slug="contributions"))
    home.add_child(instance=NewsIndexPage(title="N", slug="news"))
    home.add_child(instance=EventsPage(title="E", slug="events"))
    client.force_login(active_member)
    return page


def scripts(soup):
    return [tag for tag in soup.find_all("script") if "text-editor" in tag.get("src", "")]


@pytest.mark.parametrize("kind", KINDS)
def test_the_form_has_the_editor_once_and_the_plain_textarea(client, contributions, kind):
    soup = BeautifulSoup(client.get(f"{contributions.url}submit/{kind}/").content, "html.parser")

    textarea = soup.find(id="id_body")
    assert textarea.name == "textarea" and not textarea.has_attr("hidden")
    [mark] = soup.find_all(attrs={"name": "body_format"})
    assert mark["type"] == "hidden" and not mark.get("value")
    [template] = soup.find_all("template", attrs={"data-text-editor": True})
    assert template["data-text-editor"] == "id_body"
    [script] = scripts(soup)
    assert script["type"] == "module" and not script.text
    # It says how to write in the textarea, and the script hides it
    assert soup.find(id="id_body_helptext").get_text(strip=True)
    # The mark is for the script: nobody reads its name
    assert "Body format" not in soup.get_text()
    assert not soup.find("label", attrs={"for": mark.get("id")})


@pytest.mark.parametrize("kind", KINDS)
def test_every_button_of_the_editor_has_a_name(client, contributions, kind):
    soup = BeautifulSoup(client.get(f"{contributions.url}submit/{kind}/").content, "html.parser")
    editor = soup.find("template", attrs={"data-text-editor": True})

    assert editor.find(role="toolbar")["aria-label"]
    buttons = editor.find_all("button")
    assert [b["data-format"] for b in buttons if b.has_attr("data-format")] == [
        "bold", "italic", "heading", "bullets", "numbers", "link",
    ]
    # get_text() leaves out the text of a <template>
    assert all("".join(button.find_all(string=True)).strip() for button in buttons)
    assert {button["type"] for button in buttons} == {"button"}


@pytest.mark.parametrize("address", ["account_login", "account_signup"])
def test_other_pages_do_not_load_the_editor(client, address):
    response = client.get(reverse(address))

    assert response.status_code == 200
    assert not scripts(BeautifulSoup(response.content, "html.parser"))


def test_the_list_of_contributions_does_not_load_the_editor(client, contributions):
    assert b"text-editor" not in client.get(contributions.url).content


@pytest.mark.parametrize("language", ["it", "de", "fr", "es"])
def test_the_words_of_the_editor_are_translated(language):
    with translation.override(language):
        words = [translation.gettext(word) for word in ("Bold", "Subheading", "Remove the link")]

    assert not {"Bold", "Subheading", "Remove the link"} & set(words)


def test_the_script_puts_no_foreign_html_in_the_page():
    source = SCRIPT.read_text()

    for door in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "prompt("):
        assert door not in source
