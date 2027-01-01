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

from apps.core.exceptions import AccessDenied
from apps.core.models import SearchPage
from apps.core.wagtail_hooks import admin_colorpicker_js, admin_iconpicker_js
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
        aid_available=True,  # without helpers there is no map
        aid_location_city="Bergamo",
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
    "The page was open too long. Reload it, then search again.": "Ricarica la pagina",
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


WIDGET_TEXTS = {
    "Search address…": "Cerca un indirizzo…",
    "Search address": "Cerca un indirizzo",
    "Search": "Cerca",
    "Use my position": "Usa la mia posizione",
    "Location suggestions": "Luoghi trovati",
    "Latitude": "Latitudine",
    "Longitude": "Longitudine",
    "Enter coordinates manually": "Scrivi le coordinate",
    "Hide manual coordinates": "Nascondi le coordinate",
    "Town not found. Write it in the City field.": "Scrivi la città",
}
MAP_TEXTS = {
    "Details": "Dettagli",
    "Request Help": "Chiedi aiuto",
    "Your position": "La tua posizione",
    "Approximate area, not the exact place.": "Zona indicativa",
    "Coverage radius": "Raggio",
    "Available Helpers": "Volontari",
    "The map could not read the helpers. Use the list below.": "La mappa non ha i volontari",
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "pages, element_id, name, messages",
    [
        (("form", "admin"), "geocoder-map", "geocoder-widget.js", WIDGET_TEXTS),
        (("map",), "aid-map", "aid-map.js", MAP_TEXTS),
    ],
)
def test_the_scripts_of_the_maps_get_their_texts(
    pages, element_id, name, messages, pages_with_the_search, add_translations
):
    add_translations("it", messages)
    script = _script(name)
    found = pages_with_the_search()

    for page in pages:
        given = attributes_of(found[page], element_id)
        texts = {key: text for key, text in given.items() if key.startswith("data-msg-")}
        assert set(texts.values()) == set(messages.values()), page
        for key in texts:
            assert f"texts.msg{key.removeprefix('data-msg-').title()}" in script


@pytest.mark.parametrize("name", ["geocoder-widget.js", "admin_geocoder.js", "aid-map.js"])
def test_no_english_text_is_left_in_the_scripts_of_the_maps(name):
    script = _script(name)

    # This site has no JavaScript catalog
    assert "gettext" not in script
    for source in [*WIDGET_TEXTS, *MAP_TEXTS, "You"]:
        assert f"'{source}'" not in script


@pytest.mark.django_db
def test_the_saved_position_is_a_number_for_the_script(pages_with_the_search):
    """In Italian 45.6951 became "45,6951", which a script reads as 45."""
    html = pages_with_the_search()["form"]
    widget = BeautifulSoup(html, "html.parser").select_one("[data-initial-lat]")

    assert widget["data-initial-lat"] == "45.6951"
    assert widget["data-initial-lng"] == "9.6861"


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
        "Transport": "Mezzi",
        "Events": "Eventi",
        "People": "Persone",
        "Social": "Reti sociali",
        "Location": "Luoghi",
        "Food & Drink": "Cibo e bevande",
        "Aid & Medical": "Soccorso",
        "Tools": "Attrezzi",
        "Media": "Foto e video",
        "Commerce": "Negozi",
        "Weather": "Meteo",
        "Objects": "Oggetti",
        # The same word is also a style of the cards, "with a border"
        "icons\x04Outlined": "Solo contorno",
    }
    add_translations("it", texts)

    with translation.override("it"):
        tag = admin_iconpicker_js()

    script = _script("admin_iconpicker.js")
    for source, text in texts.items():
        attribute = re.search(rf'data-msg-(\w+)="{re.escape(text)}"', tag).group(1)
        assert f"messages.msg{attribute.title()}" in script
        assert f"'{source.split('\x04')[-1]}'" not in script
    assert script.count("{ label: messages.msg") == script.count("{ label: ") == 13


def test_color_picker_receives_its_translated_name(add_translations):
    add_translations("it", {"Colour picker": 'Scegli il "colore"'})

    with translation.override("it"):
        tag = BeautifulSoup(admin_colorpicker_js(), "html.parser").script

    assert tag["data-msg-label"] == 'Scegli il "colore"'
    script = _script("admin_colorpicker.js")
    assert "document.currentScript.dataset" in script
    assert 'setAttribute("aria-label", messages.msgLabel)' in script
    assert "Colour picker" not in script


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
    source = "Only active members can express interest in partner events."
    add_translations("it", {source: "Solo per i soci."})
    request = rf.post("/")
    request.user = ClubUser(username="expired")

    with translation.override("it"), pytest.raises(AccessDenied, match=r"^Solo per i soci\. "):
        FederationInfoPage().set_interest_view(request, "club", "event")
