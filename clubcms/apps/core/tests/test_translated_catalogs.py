"""
makemessages fills a new string with the translation of a similar one and marks
it `fuzzy`. Once somebody removed the flags without reading the guesses, and the
admin showed "Coordinates" on the button that terminates a card.

A wrong guess cannot be recognised in general: many strings share a correct
translation ("Close" and "Dismiss"). These tests cover what can be checked
without false alarms.
"""

import re
from pathlib import Path

import polib
import pytest

LOCALE_DIR = Path(__file__).resolve().parents[3] / "locale"
LANGUAGES = ("it", "de", "fr", "es")

# Buttons and states where a wrong word makes somebody do the wrong thing.
DECISIVE = {
    "Approve": ("Approva", "Genehmigen", "Approuver", "Aprobar"),
    "Reject": ("Rifiuta", "Ablehnen", "Refuser", "Rechazar"),
    "Suspend": ("Sospendi", "Sperren", "Suspendre", "Suspender"),
    "Reactivate": ("Riattiva", "Reaktivieren", "Réactiver", "Reactivar"),
    "Terminate": ("Chiudi definitivamente", "Beenden", "Résilier", "Dar de baja"),
    "Issue Card": (
        "Emetti tessera",
        "Karte ausstellen",
        "Émettre la carte",
        "Emitir tarjeta",
    ),
    "Delete": ("Elimina", "Löschen", "Supprimer", "Eliminar"),
    "Remove": ("Rimuovi", "Entfernen", "Supprimer", "Eliminar"),
    "Cancel": ("Annulla", "Abbrechen", "Annuler", "Cancelar"),
    "Submit": ("Invia", "Absenden", "Envoyer", "Enviar"),
    "Unsubscribe": (
        "Disiscriviti",
        "Abmelden",
        "Se désabonner",
        "Cancelar suscripción",
    ),
    "Yes": ("Sì", "Ja", "Oui", "Sí"),
    "No": ("No", "Nein", "Non", "No"),
    "Pending": ("In attesa", "Ausstehend", "En attente", "Pendiente"),
    "Available": ("Disponibile", "Verfügbar", "Disponible", "Disponible"),
    "Suspended": ("Sospesa", "Gesperrt", "Suspendu", "Suspendido"),
    "Terminated": ("Chiusa", "Beendet", "Résilié", "Dado de baja"),
    "Expired": ("Scaduto", "Abgelaufen", "Expiré", "Caducado"),
}
# The same words about a card, which is feminine in three of the languages.
DECISIVE_ON_A_CARD = {
    "Suspended": ("Sospesa", "Gesperrt", "Suspendue", "Suspendida"),
    "Terminated": ("Chiusa", "Beendet", "Résiliée", "Dada de baja"),
    "Expired": ("Scaduta", "Abgelaufen", "Expirée", "Caducada"),
    "Not valid": ("Non valida", "Ungültig", "Non valable", "No válida"),
}


@pytest.fixture(params=LANGUAGES)
def language(request):
    return request.param


@pytest.fixture
def catalog(language):
    return polib.pofile(str(LOCALE_DIR / language / "LC_MESSAGES" / "django.po"))


def test_no_guess_waits_for_a_review(catalog):
    assert [entry.msgid for entry in catalog if entry.fuzzy] == []


def test_decisive_labels_say_what_they_do(catalog, language):
    column = LANGUAGES.index(language)
    expected = {
        (context, source): words[column]
        for context, table in (
            (None, DECISIVE),
            ("membership card", DECISIVE_ON_A_CARD),
        )
        for source, words in table.items()
    }
    decisive = {source for _context, source in expected}

    found = {
        (entry.msgctxt, entry.msgid): entry.msgstr
        for entry in catalog
        if entry.msgid in decisive
    }

    assert found == expected


def test_sentences_are_not_left_in_english(catalog):
    assert [
        entry.msgid
        for entry in catalog
        if entry.msgstr == entry.msgid
        and " " in entry.msgid
        and entry.msgid.endswith(".")
    ] == []


def test_spanish_speaks_to_the_reader_as_tu():
    path = LOCALE_DIR / "es" / "LC_MESSAGES" / "django.po"
    formal = re.compile(
        r"\b(usted(es)?|inténtelo|introduzca|debe aceptar|está registrado|reciba nuestro|"
        r"active esto|corrija|proponga|mostró interés|se inscribió|donde nació|"
        r"donde normalmente se encuentra)\b",
        re.I,
    )

    assert [e.msgstr for e in polib.pofile(str(path)) if formal.search(e.msgstr)] == []
