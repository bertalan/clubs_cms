"""Texts that reach people through templates and scripts can be translated.

The scripts are checked in their source: the test image has no JavaScript
runtime.
"""

import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.urls import reverse
from django.utils import timezone, translation
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.core.wagtail_hooks import admin_iconpicker_js
from apps.factories import ClubUserFactory
from apps.federation.models import ExternalEvent, FederationInfoPage
from apps.members.models import ClubUser, MembersAreaPage
from apps.mutual_aid.models import MutualAidPage
from apps.website import views_admin

BASE_DIR = Path(settings.BASE_DIR)
TRANS_WITH_ESCAPES = re.compile(r"\{%\s*trans(late)?\s[^%]*\\")


def _script(name):
    return (BASE_DIR / "static/js" / name).read_text()


def test_no_escapes_in_translated_strings():
    """makemessages cuts a string at the first \\", so its translation is lost."""
    cut = [
        str(path.relative_to(BASE_DIR))
        for folder in ("templates", "apps")
        for path in (BASE_DIR / folder).rglob("*.html")
        if TRANS_WITH_ESCAPES.search(path.read_text())
    ]

    assert cut == []


@pytest.mark.django_db
def test_search_page_gives_its_script_translated_messages(rf, add_translations):
    messages = {
        "This browser cannot detect your location": "Posizione non disponibile",
        "Detecting location…": "Ricerca della posizione…",
        "Location access denied": "Accesso alla posizione negato",
        "Could not detect location": "Posizione non trovata",
    }
    add_translations("it", messages)
    page = Page.objects.get(depth=2).add_child(
        instance=SearchPage(title="Search", slug="search-x")
    )

    with translation.override("it"):
        content = page.serve(rf.get("/")).render().content.decode()

    status = re.search(r'<span class="search-geo__status"[^>]*>', content).group()
    assert 'role="status"' in status
    script = _script("geo-search.js")
    for source, text in messages.items():
        attribute = re.search(rf'data-msg-(\w+)="{re.escape(text)}"', status).group(1)
        assert f"status.dataset.msg{attribute.title()}" in script
        assert source not in script


def attributes_of(html, element_id):
    return BeautifulSoup(html, "html.parser").select_one(f"#{element_id}").attrs


@pytest.fixture
def pages_with_the_search(all_functions_on, client, admin_client):
    """The HTML of each page with an address search, in Italian."""
    home = Page.objects.get(depth=2)
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members-x"))
    aid = home.add_child(instance=MutualAidPage(title="Help", slug="help-x"))
    member = ClubUserFactory(
        membership_expiry=timezone.localdate(),
        aid_coordinates="45.6951,9.6861",
    )
    client.force_login(member)
    language = {"accept-language": "it"}

    def read():
        with translation.override("it"):
            return {
                "form": client.get(f"{area.url}aid/".replace("/en/", "/it/"), headers=language).text,
                "map": client.get(aid.url.replace("/en/", "/it/"), headers=language).text,
                "admin": admin_client.get("/admin/", headers=language).text,
            }

    return read


SEARCH_TEXTS = {
    "Searching…": "Cerco…",
    "The address search does not answer now. Try again in a minute.": "Non risponde",
    "This browser cannot detect your location": "Posizione non disponibile",
    "Detecting location…": "Ricerca della posizione…",
    "Location access denied": "Accesso negato",
    "Could not detect location": "Posizione non trovata",
}


@pytest.mark.django_db
def test_the_address_search_gets_its_address_and_its_texts(
    pages_with_the_search, add_translations
):
    add_translations("it", SEARCH_TEXTS)
    script = _script("address-search.js")

    for name, html in pages_with_the_search().items():
        given = attributes_of(html, "address-search")
        assert given["data-url"] == reverse("address_search"), name
        texts = {key: text for key, text in given.items() if key.startswith("data-msg-")}
        assert set(texts.values()) == set(SEARCH_TEXTS.values()), name
        for key in texts:
            assert f"source.msg{key.removeprefix('data-msg-').title()}" in script
        # The script comes before the one that uses it
        assert html.index("js/address-search") < html.index(
            "js/aid-map" if name == "map" else "js/geocoder-widget"
        )


def test_icon_picker_leaves_its_own_search_box_alone():
    assert "input.closest('.iconpicker')) return false" in _script(
        "admin_iconpicker.js"
    )


def test_icon_picker_receives_translated_texts(add_translations):
    texts = {
        "Choose icon": "Scegli icona",
        "Clear icon": "Togli icona",
        "Search icons…": "Cerca icone…",
        "No icons found": "Nessuna icona trovata",
    }
    add_translations("it", texts)

    with translation.override("it"):
        tag = admin_iconpicker_js()

    script = _script("admin_iconpicker.js")
    for source, text in texts.items():
        attribute = re.search(rf'data-msg-(\w+)="{re.escape(text)}"', tag).group(1)
        assert f"messages.msg{attribute.title()}" in script
        assert source not in script


@pytest.mark.parametrize(
    "view, source",
    [
        (views_admin.MaintenanceView, "Maintenance"),
        (views_admin.SendNewsletterView, "Send Newsletter"),
        (views_admin.PreviewNewsletterView, "Preview Newsletter"),
    ],
)
def test_title_of_an_admin_page_follows_the_language(view, source, add_translations):
    add_translations("it", {source: "Titolo"})

    with translation.override("it"):
        assert str(view.page_title) == "Titolo"


def test_status_of_a_partner_event_follows_the_language(add_translations):
    add_translations("it", {"Postponed": "Rinviato"})
    event = ExternalEvent(event_status="EventPostponed")

    with translation.override("it"):
        assert event.get_event_status_display() == "Rinviato"


def test_refusal_of_an_expired_member_follows_the_language(db, rf, add_translations):
    source = "Access denied. Active membership is required."
    add_translations("it", {source: "Accesso negato"})
    request = rf.post("/")
    request.user = ClubUser(username="expired")

    with translation.override("it"):
        response = FederationInfoPage().set_interest_view(request, "club", "event")

    assert (response.status_code, response.content.decode()) == (403, "Accesso negato")
