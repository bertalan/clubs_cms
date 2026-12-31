"""
A site that is light or dark like the device of each visitor.

The dark rules have one source, and the page needs no script to choose the version.
That both versions are readable is in test_theme_contrast.py.
"""

import json
import re
from importlib import import_module
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.conf import settings as django_settings
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.templatetags.static import static
from wagtail.models import Site

from apps.core.theming import readability, registry, resolver, sync
from apps.core.theming.automatic import (
    DARK,
    LIGHT,
    SOURCE,
    AutomaticStylesheets,
    CannotFollow,
    automatic,
    follow_device,
)
from apps.core.theming.contract import SAMPLE_SCHEMES
from apps.core.theming.models import Theme
from apps.factories import ClubUserFactory, ColorSchemeFactory
from apps.website.models import SiteSettings

from .css_page import CSS, _read, split

PAGE = "/en/account/login/"
THEMES = registry.installed().themes
SHEETS = ["base.css", *(f"themes/{slug}/main.css" for slug in THEMES)]
LIGHT_COLOURS = SAMPLE_SCHEMES["racing red"][1]
DARK_COLOURS = SAMPLE_SCHEMES["dark brand on dark"][1]


@pytest.fixture()
def site_settings(db):
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


@pytest.fixture()
def light(db):
    return ColorSchemeFactory(name="Day", **LIGHT_COLOURS)


@pytest.fixture()
def dark(db):
    return ColorSchemeFactory(name="Night", **DARK_COLOURS, is_dark_mode=True)


def save(site_settings, **values):
    SiteSettings.objects.filter(pk=site_settings.pk).update(**values)
    # Not refresh_from_db: the colour schemes too must be read again.
    return SiteSettings.objects.get(pk=site_settings.pk)


def page_of(client):
    response = client.get(PAGE)
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def stylesheets(page):
    links = page.head.find_all("link", rel="stylesheet")
    return [link["href"] for link in links if "/static/css/" in link["href"]]


# -- The stylesheets --------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "made"),
    [
        (".a { color: red }", ".a { color: red }"),
        (".dark-mode { color: red }", f"@media {DARK} {{:root {{ color: red }}}}"),
        ("html.dark-mode .a{}", f"@media {DARK} {{html:root .a{{}}}}"),
        ("html:not(.dark-mode) .a{}", f"@media {LIGHT} {{html:not(.dark-mode) .a{{}}}}"),
        (".a,.dark-mode .b{}", f".a{{}}\n@media {DARK} {{:root .b{{}}}}"),
        (
            ".dark-mode :is(.a, :not(.b, .c)),.dark-mode .d{}",
            f"@media {DARK} {{:root :is(.a, :not(.b, .c)),:root .d{{}}}}",
        ),
        ("/* .dark-mode */.a{}", ".a{}"),
        ("@media print{.dark-mode .a{}}", f"@media print{{@media {DARK} {{:root .a{{}}}}}}"),
        (".a{.dark-mode &{}}", f".a{{@media {DARK} {{:root &{{}}}}}}"),
        (".dark-mode-toggle,.a--dark-mode{}", ".dark-mode-toggle,.a--dark-mode{}"),
        (".dark-mode .dark-mode-toggle{}", f"@media {DARK} {{:root .dark-mode-toggle{{}}}}"),
        ('.a[href=".dark-mode"]{}', '.a[href=".dark-mode"]{}'),
        ('.dark-mode .a[title="b, c"]{}', f'@media {DARK} {{:root .a[title="b, c"]{{}}}}'),
        (r".dark-mode .a\,b{}", rf"@media {DARK} {{:root .a\,b{{}}}}"),
        ('.a{content:"/*"}.b{content:"*/"}', '.a{content:"/*"}.b{content:"*/"}'),
        (".dark-mode .a{content:'}'}", f"@media {DARK} {{:root .a{{content:'}}'}}}}"),
        (".a{background:url(b/*.png)}.b{}", ".a{background:url(b/*.png)}.b{}"),
        (
            ".dark-mode .a:not(:is(.b, :not(.c, .d))),.e{}",
            f".e{{}}\n@media {DARK} {{:root .a:not(:is(.b, :not(.c, .d))){{}}}}",
        ),
    ],
)
def test_the_device_decides_if_a_dark_rule_counts(written, made):
    assert follow_device(written) == made


@pytest.mark.parametrize(
    "written",
    [
        ".dark-mode { .a { color: red } }",
        ".dark-mode { color: red; .a { color: blue } }",
        ".dark-mode .a { @media print { color: red } }",
        "html:not(.dark-mode) { .a { color: red } }",
        ":is(.dark-mode .a, .b) { color: red }",
        ":where(.dark-mode, .b) .a { color: red }",
        "html:not(.dark-mode, .b) { color: red }",
        "body:has(.dark-mode) { color: red }",
        ".a:not(.dark-mode) { color: red }",
        ".b, :not(.dark-mode) .a { color: red }",
        "@scope (.dark-mode) { .a { color: red } }",
        "@supports selector(.dark-mode) { .a { color: red } }",
        "[class~='dark-mode'] .a { color: red }",
        ".dark-mode .a { color: red",
    ],
)
def test_a_dark_rule_that_the_code_cannot_write_again_is_an_error(written):
    with pytest.raises(CannotFollow, match="dark-mode"):
        follow_device(f".first {{ color: red }}\n{written}")


@pytest.mark.parametrize("sheet", SHEETS)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_device_gets_every_rule_of_its_version_in_the_same_place(sheet, mode):
    def counts(selector):
        if ":not(.dark-mode)" in selector:
            return mode == "light"
        return mode == "dark" or ".dark-mode" not in selector

    fixed = [
        (selector.replace(".dark-mode", ":root") if mode == "dark" else selector, declarations)
        for selectors, declarations in _read(sheet)
        # In a mixed rule those for both versions come first. It makes no difference.
        for selector in sorted(split(selectors), key=lambda one: ".dark-mode" in one)
        if counts(selector)
    ]
    asked = [
        (selector, declarations)
        for selectors, declarations in _read(sheet, mode)
        for selector in split(selectors)
    ]

    assert asked == fixed


def test_every_stylesheet_with_dark_rules_has_an_automatic_version():
    for file in CSS.rglob("*.css"):
        name = f"css/{file.relative_to(CSS).as_posix()}"
        if ".dark-mode" in file.read_text():
            assert SOURCE.fullmatch(name), name


def test_no_theme_asks_the_device_by_itself():
    """A club that chooses the light version must not get a dark piece."""
    for sheet in SHEETS:
        assert "prefers-color-scheme" not in (CSS / sheet).read_text(), sheet


# -- The files --------------------------------------------------------------------


@pytest.mark.parametrize("sheet", SHEETS)
def test_the_development_server_finds_the_automatic_version(sheet):
    file = finders.find(automatic(f"css/{sheet}"))

    assert Path(file).read_text() == follow_device((CSS / sheet).read_text())
    assert not Path(file).is_relative_to(django_settings.BASE_DIR)


@pytest.mark.parametrize(
    "name",
    [
        "css/missing.auto.css",
        "css/search.auto.css",
        "css/themes/none/main.auto.css",
        "css/base.auto.auto.css",
        "js/on-click.auto.css",
    ],
)
def test_nothing_else_has_an_automatic_version(name):
    assert finders.find(name) is None


def test_a_changed_stylesheet_changes_its_automatic_version(make_theme, settings):
    make_theme("sunrise", css=".dark-mode { color: red }")
    source = Path(finders.find("css/themes/sunrise/main.css"))
    before = Path(finders.find("css/themes/sunrise/main.auto.css")).read_text()

    source.write_text(".dark-mode { color: blue }")

    after = Path(finders.find("css/themes/sunrise/main.auto.css")).read_text()
    assert ("red" in before, "blue" in after) == (True, True)


def test_a_live_site_has_the_automatic_versions(settings, tmp_path):
    """With the hash in the name, and with the addresses of the fonts still right."""
    settings.STATIC_ROOT = tmp_path / "static"
    settings.STATICFILES_FINDERS = [
        "django.contrib.staticfiles.finders.FileSystemFinder",
        "apps.core.theming.automatic.AutomaticStylesheets",
    ]
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
        },
    }
    call_command("collectstatic", interactive=False, verbosity=0)

    for sheet in SHEETS:
        address = static(automatic(f"css/{sheet}"))
        assert re.search(r"\.auto\.[0-9a-f]{12}\.css$", address)
        file = settings.STATIC_ROOT / address.removeprefix("/static/")
        css = file.read_text()
        assert DARK in css
        for font in re.findall(r'url\("([^":]+\.woff2)"\)', css):
            assert (file.parent / font).resolve().exists(), font


BROKEN = ".a { color: red } .dark-mode { .a { color: blue } }"


def test_a_theme_that_cannot_follow_the_device_stops_neither_the_pages_nor_a_release(
    client, site_settings, light, make_theme, settings, tmp_path
):
    """Its site is light for everybody, and the check says why."""
    make_theme("broken", css=BROKEN)
    sync.sync()
    save(site_settings, theme="broken", appearance="auto", color_scheme=light)

    page = page_of(client)

    assert not page.html.has_attr("class")
    assert stylesheets(page) == ["/static/css/base.css", "/static/css/themes/broken/main.css"]
    assert not page.head.find("meta", attrs={"name": "color-scheme"})
    (style,) = page.head.find_all("style")
    assert not style.has_attr("media")
    (warning,) = AutomaticStylesheets().check()
    assert warning.id == "core.W005"
    assert not warning.is_serious()  # collectstatic goes on
    assert "css/themes/broken/main.css" in warning.msg
    # The menu of a demo names the file of every theme: without it, that page breaks.
    assert Path(finders.find("css/themes/broken/main.auto.css")).read_text() == BROKEN


def test_a_site_without_the_stylesheet_of_its_theme_still_answers(client, site_settings, monkeypatch):
    monkeypatch.setattr(resolver, "_stylesheet", lambda slug: "")
    save(site_settings, theme="gone", appearance="auto")
    Theme.objects.update(is_missing=True)

    assert page_of(client).head.find("meta", attrs={"name": "color-scheme"})


def test_the_stylesheets_of_the_project_can_follow_the_device():
    assert AutomaticStylesheets().check() == []



# -- The page ---------------------------------------------------------------------


@pytest.mark.parametrize("slug", THEMES)
def test_an_automatic_page_leaves_the_choice_to_the_device(client, site_settings, slug):
    save(site_settings, theme=slug, appearance="auto")

    page = page_of(client)

    assert not page.html.has_attr("class")
    assert stylesheets(page) == [
        "/static/css/base.auto.css",
        f"/static/css/themes/{slug}/main.auto.css",
    ]
    # Before the stylesheets arrive the browser already fills the page with the right one.
    assert page.head.find("meta", attrs={"name": "color-scheme"})["content"] == "light dark"
    assert not page.head.find("style")


@pytest.mark.parametrize(("appearance", "classes"), [("light", None), ("dark", ["dark-mode"])])
def test_a_fixed_page_does_not_ask_the_device(client, site_settings, appearance, classes):
    save(site_settings, appearance=appearance, pwa_name="Club")

    page = page_of(client)

    assert page.html.get("class") == classes
    assert "/static/css/base.css" in stylesheets(page)
    assert not any("auto" in address for address in stylesheets(page))
    assert "prefers-color-scheme" not in str(page.head)
    assert not page.head.find("meta", attrs={"name": "color-scheme"})


@pytest.mark.parametrize("appearance", ["light", "dark"])
def test_a_colour_scheme_still_decides_between_light_and_dark(
    client, site_settings, light, dark, appearance
):
    """As before the choice existed: a dark page needs colours that are made for it."""
    save(site_settings, appearance=appearance, color_scheme=light)
    assert not page_of(client).html.has_attr("class")

    save(site_settings, color_scheme=dark)
    assert page_of(client).html["class"] == ["dark-mode"]


@pytest.mark.parametrize("slug", THEMES)
def test_each_device_gets_the_colours_of_its_scheme(client, site_settings, light, dark, slug):
    """The same values as on a site that has only that version."""
    fixed = [
        resolver.for_settings(save(site_settings, theme=slug, color_scheme=scheme)).scheme_css
        for scheme in (light, dark)
    ]
    save(site_settings, appearance="auto", color_scheme=light, color_scheme_dark=dark)

    styles = page_of(client).head.find_all("style")

    assert [style["media"] for style in styles] == [LIGHT, DARK]
    for style, values in zip(styles, fixed):
        assert dict(re.findall(r"(--[\w-]+): ([^;]+);", style.string)) == values


@pytest.mark.parametrize("own", ["light", "dark"])
def test_without_a_scheme_a_version_keeps_the_colours_of_the_theme(
    client, site_settings, light, dark, own
):
    """A club with one scheme: the code does not make up the other one."""
    save(site_settings, appearance="auto", color_scheme={"light": light, "dark": dark}[own])

    (style,) = page_of(client).head.find_all("style")

    assert style["media"] == {"light": LIGHT, "dark": DARK}[own]


def test_the_theme_menu_of_a_demo_has_the_automatic_stylesheets(client, site_settings, settings):
    settings.DEMO_SITE = True
    save(site_settings, appearance="auto")

    choices = page_of(client).select("#theme-switcher-select option")

    assert choices
    assert all(one["data-stylesheet"].endswith("/main.auto.css") for one in choices)


# -- What does not follow the device ----------------------------------------------


def test_what_is_not_a_page_keeps_the_light_version(client, site_settings, light, dark):
    """The card, the emails and the installed app are the same for everybody."""
    fixed = resolver.for_settings(save(site_settings, theme="zen", color_scheme=light))
    active = resolver.for_settings(
        save(site_settings, appearance="auto", color_scheme=light, color_scheme_dark=dark)
    )

    assert active.colours == fixed.colours
    assert active.app_colours == fixed.app_colours
    app = json.loads(client.get("/manifest.json").content)
    assert app["theme_color"] == fixed.app_colours["theme_color"]


# -- Admin ------------------------------------------------------------------------


def test_the_scheme_for_the_dark_version_must_be_dark(site_settings, light, dark):
    site_settings.color_scheme_dark = dark
    site_settings.clean()

    site_settings.color_scheme_dark = light
    with pytest.raises(ValidationError) as caught:
        site_settings.clean()
    assert list(caught.value.message_dict) == ["color_scheme_dark"]


def test_the_settings_offer_the_three_choices(client, site_settings):
    client.force_login(ClubUserFactory(is_superuser=True))

    response = client.get(f"/admin/settings/website/sitesettings/{site_settings.site_id}/")
    page = BeautifulSoup(response.content, "html.parser")

    field = page.find(attrs={"name": "appearance"})
    assert [option["value"] for option in field.find_all("option")] == ["light", "dark", "auto"]
    assert page.find("input", attrs={"name": "color_scheme_dark"})


def test_a_text_that_is_hard_to_read_in_one_version_is_named(site_settings, light):
    pale = ColorSchemeFactory(
        name="Pale", **(DARK_COLOURS | {"text_primary": "#444444"}), is_dark_mode=True
    )
    values = {"theme": "zen", "color_scheme": light, "color_scheme_dark": pale}
    fixed = resolver.for_settings(save(site_settings, **values))
    active = resolver.for_settings(save(site_settings, appearance="auto"))

    assert "Pale" not in dict(readability.by_scheme(fixed))
    assert "Text" in {str(spot.name) for spot in dict(readability.by_scheme(active))["Pale"]}
    assert "“Pale”" in readability.club_warning(active)


def test_a_change_to_the_dark_scheme_names_the_site_that_uses_it(client, site_settings, dark):
    client.force_login(ClubUserFactory(is_superuser=True))
    save(site_settings, theme="zen", appearance="auto", color_scheme_dark=dark)
    data = {"name": "Night", **DARK_COLOURS, "text_primary": "#444444", "is_dark_mode": "on"}

    page = client.post(f"/admin/snippets/website/colorscheme/edit/{dark.pk}/", data, follow=True)

    assert "hard to read" in page.content.decode()


# -- Sites that are already there -------------------------------------------------


@pytest.mark.parametrize("colours", [None, "light", "dark"])
def test_a_site_keeps_the_version_it_has(client, site_settings, light, dark, colours):
    scheme = {"light": light, "dark": dark}.get(colours)
    save(site_settings, color_scheme=scheme)
    before = page_of(client).html.get("class")

    migration = import_module("apps.website.migrations.0063_appearance_of_the_dark_sites")
    migration.keep_the_version(apps, None)

    site_settings.refresh_from_db()
    assert site_settings.appearance == ("dark" if colours == "dark" else "light")
    assert page_of(client).html.get("class") == before
