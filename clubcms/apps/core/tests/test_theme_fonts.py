"""The fonts of the themes come from the site: manifest, stylesheet and files agree."""

import posixpath
import re

import pytest
from django.conf import settings as django_settings
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.templatetags.static import static
from wagtail.models import Site

from apps.core.theming import registry
from apps.website.models import SiteSettings

THEMES = registry.installed().themes
WITH_FONTS = [slug for slug, theme in THEMES.items() if theme.files.get("fonts")]
FACE = re.compile(r"@font-face\s*{(.*?)}", re.S)
PRELOAD = re.compile(r'<link rel="preload" href="([^"]+)" as="font"[^>]*>')
SYSTEM_FONTS = {"system-ui", "Segoe UI"}


def css_of(theme):
    return (django_settings.BASE_DIR / "static" / theme.legacy_css).read_text()


def faces(theme):
    """The @font-face rules of the stylesheet, as dictionaries."""
    for block in FACE.findall(css_of(theme)):
        yield dict(
            re.match(r"\s*([a-z-]+):\s*(.*)", line, re.S).groups()
            for line in block.split(";")
            if line.strip()
        )


def static_name(theme, face):
    """The name of the file for ``static``, from the address in the stylesheet."""
    [address] = re.findall(r'url\("([^"]+)"\)', face["src"])
    return posixpath.normpath(posixpath.join(posixpath.dirname(theme.legacy_css), address))


def html_with(client, slug):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"theme": slug})
    response = client.get("/en/account/login/")
    assert response.status_code == 200
    return response.content.decode()


def test_these_themes_have_their_own_fonts():
    assert WITH_FONTS == ["heritage", "tricolore", "velocity"]


@pytest.mark.parametrize("slug", THEMES)
def test_the_stylesheet_and_the_manifest_name_the_same_fonts(slug):
    theme = THEMES[slug]

    in_css = {static_name(theme, face) for face in faces(theme)}

    assert in_css == {f"themes/{slug}/{name}" for name in theme.files.get("fonts", [])}
    for name in in_css:
        assert finders.find(name), name


@pytest.mark.parametrize("slug", THEMES)
def test_the_first_font_of_every_text_is_there(slug):
    theme = THEMES[slug]
    values = theme.values(theme.modes[0])
    wanted = {
        values[name].split(",")[0].strip("' ") for name in ("font-body", "font-heading")
    }

    assert wanted - SYSTEM_FONTS == {face["font-family"].strip("'") for face in faces(theme)}


@pytest.mark.parametrize("slug", WITH_FONTS)
def test_the_text_shows_before_the_font_arrives(slug):
    assert {face["font-display"] for face in faces(THEMES[slug])} == {"swap"}


@pytest.mark.parametrize("slug", THEMES)
def test_the_page_asks_early_for_the_fonts_of_the_first_screen(client, db, slug):
    theme = THEMES[slug]

    found = PRELOAD.findall(html_with(client, slug))

    names = theme.files.get("preload", [])
    assert found == [static(f"themes/{slug}/{name}") for name in names]
    assert bool(names) == (slug in WITH_FONTS)


def test_a_live_site_has_every_file_that_the_stylesheets_name(client, db, settings, tmp_path):
    """collectstatic stops at a missing file, and the early request is not a second one."""
    settings.STATIC_ROOT = tmp_path / "static"
    settings.STATICFILES_FINDERS = [
        "django.contrib.staticfiles.finders.FileSystemFinder"
    ]
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
        },
    }
    call_command("collectstatic", interactive=False, verbosity=0)

    # The other pages need the files of the apps too: read the addresses only.
    for slug in WITH_FONTS:
        theme = THEMES[slug]
        css = (settings.STATIC_ROOT / static(theme.legacy_css).removeprefix("/static/")).read_text()
        for name in theme.files["preload"]:
            address = static(f"themes/{slug}/{name}")
            assert (settings.STATIC_ROOT / address.removeprefix("/static/")).is_file()
            assert f"/{address.rpartition('/')[2]}" in css
