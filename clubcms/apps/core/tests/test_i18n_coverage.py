"""
The five catalogs hold every string of the code, each with its text.

makemessages itself finds the strings, on a copy of the source. So these tests see what it
would add to the catalogs: contexts, plurals and texts on more lines included.
"""

import shutil
from pathlib import Path

import polib
import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings

LOCALE_DIR = Path(settings.BASE_DIR) / "locale"
LANGUAGES = [code for code, _name in settings.LANGUAGES]
SOURCE_FOLDERS = ("apps", "clubcms", "templates", "themes")
SOURCE_FILES = {".py", ".html", ".txt"}


def _catalog(locale_dir, language):
    return polib.pofile(str(locale_dir / language / "LC_MESSAGES" / "django.po"))


def _strings(catalog):
    return {
        (entry.msgctxt or "", entry.msgid, entry.msgid_plural or "")
        for entry in catalog
        if not entry.obsolete
    }


def _only_source(folder, names):
    """What copytree leaves out: other files, and the tests, which nobody reads on the site."""
    return [
        name
        for name in names
        if name in ("tests", "locale", "__pycache__")
        or not (Path(folder, name).is_dir() or Path(name).suffix in SOURCE_FILES)
    ]


@pytest.fixture(scope="module")
def strings_of_the_source(tmp_path_factory):
    copy = tmp_path_factory.mktemp("source")
    for folder in SOURCE_FOLDERS:
        shutil.copytree(Path(settings.BASE_DIR) / folder, copy / folder, ignore=_only_source)
    locale_dir = copy / "locale"
    locale_dir.mkdir()

    with pytest.MonkeyPatch.context() as patch, override_settings(LOCALE_PATHS=[locale_dir]):
        patch.chdir(copy)
        call_command("makemessages", locale=["en"], verbosity=0)

    found = _strings(_catalog(locale_dir, "en"))
    assert found, "makemessages found no string"
    return found


def test_every_language_has_a_catalog():
    assert {path.parts[-3] for path in LOCALE_DIR.glob("*/LC_MESSAGES/django.po")} == set(LANGUAGES)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_string_of_the_source_is_in_the_catalog(language, strings_of_the_source):
    missing = strings_of_the_source - _strings(_catalog(LOCALE_DIR, language))

    assert sorted(missing) == [], "Run `make makemessages`, then translate: docs/i18n-seo.md"


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_string_of_the_catalog_has_its_text(language):
    empty_or_guessed = [
        entry.msgid
        for entry in _catalog(LOCALE_DIR, language)
        if not entry.obsolete and not entry.translated()
    ]

    assert empty_or_guessed == [], "Translate them: docs/i18n-seo.md"
