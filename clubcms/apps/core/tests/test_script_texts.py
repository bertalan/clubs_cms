"""Texts that reach people through templates and scripts can be translated.

The scripts are checked in their source: the test image has no JavaScript
runtime.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.utils import translation
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.core.wagtail_hooks import admin_iconpicker_js
from apps.federation.models import ExternalEvent, FederationInfoPage
from apps.members.models import ClubUser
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
        "Outlined": "Solo contorno",
    }
    add_translations("it", texts)

    with translation.override("it"):
        tag = admin_iconpicker_js()

    script = _script("admin_iconpicker.js")
    for source, text in texts.items():
        attribute = re.search(rf'data-msg-(\w+)="{re.escape(text)}"', tag).group(1)
        assert f"messages.msg{attribute.title()}" in script
        assert f"'{source}'" not in script
    assert script.count("{ label: messages.msg") == script.count("{ label: ") == 13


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
