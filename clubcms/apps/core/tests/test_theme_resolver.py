"""The installed themes and what a site shows with each of them."""

import json
import re
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse
from wagtail.models import Site

from apps.core import checks
from apps.core.theming import registry, resolver, sync
from apps.core.theming.colour import (
    TEXT_MINIMUM,
    UI_MINIMUM,
    contrast,
    lowest_contrast,
)
from apps.core.theming.contract import SAMPLE_SCHEMES
from apps.core.theming.models import Theme
from apps.factories import ClubUserFactory, ColorSchemeFactory
from apps.website.models import SiteSettings

INSTALLED = registry.installed().themes
PAGE = "/en/account/login/"


@pytest.fixture()
def site_settings(db):
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


def save(site_settings, **values):
    """Without the checks of the admin, like data that is already there."""
    SiteSettings.objects.filter(pk=site_settings.pk).update(**values)
    site_settings.refresh_from_db()
    return site_settings


def head_of(client):
    response = client.get(PAGE)
    assert response.status_code == 200
    return response.content.decode().partition("</head>")[0]


def theme_links(head):
    return re.findall(r'<link rel="stylesheet" href="(/static/css/themes/[^"]*)">', head)


# -- Registry -------------------------------------------------------------------


def test_every_bundled_theme_is_valid():
    assert INSTALLED
    assert not registry.installed().broken


def test_a_new_folder_is_a_new_theme(make_theme):
    make_theme("sunrise")

    assert list(registry.installed().themes) == ["sunrise"]


def test_a_broken_theme_is_left_out_with_its_errors(make_theme):
    make_theme("good")
    folder = make_theme("bad", changes={'"#C46A1B"': '"red"'})

    installed = registry.installed()

    assert list(installed.themes) == ["good"]
    assert installed.broken == {
        folder / "theme.toml": ["tokens.light.accent: invalid value 'red'"]
    }


def test_hidden_folders_and_files_are_not_themes(make_theme):
    root = make_theme("good").parent
    (root / "_starter").mkdir()
    (root / ".git").mkdir()
    (root / "README.md").write_text("Themes")

    assert list(registry.installed().themes) == ["good"]
    assert not registry.installed().broken


def test_two_themes_cannot_have_the_same_name(make_theme, settings, tmp_path):
    first = make_theme("twin")
    second = make_theme("twin", parent=tmp_path / "more")
    settings.THEME_DIRS = [first.parent, second.parent]

    installed = registry.installed()

    assert installed.themes["twin"].folder == first
    assert installed.broken == {second / "theme.toml": [f"slug: {first} has the same one"]}


def test_a_missing_stylesheet_is_an_error(make_theme):
    add = '\n[migration]\nstack = "legacy"\nlegacy_css = "css/themes/sample/main.css"\n'
    folder = make_theme(add=add)

    assert registry.installed().broken[folder / "theme.toml"] == [
        "migration.legacy_css: css/themes/sample/main.css is not in the static files"
    ]


def test_without_the_folder_there_are_no_themes(settings, tmp_path):
    settings.THEME_DIRS = [tmp_path / "missing"]

    assert not registry.installed().themes


def test_the_system_check_shows_the_errors(make_theme):
    assert checks.themes_are_valid(None) == []

    make_theme("bad", changes={'"#C46A1B"': '"red"'})
    (warning,) = checks.themes_are_valid(None)

    assert warning.id == "core.W003"
    assert "bad/theme.toml: tokens.light.accent: invalid value 'red'" in warning.msg


# -- Pages ----------------------------------------------------------------------


@pytest.mark.parametrize("slug", INSTALLED)
def test_a_page_loads_the_stylesheet_of_its_theme(client, site_settings, slug):
    save(site_settings, theme=slug)

    head = head_of(client)

    assert theme_links(head) == [f"/static/css/themes/{slug}/main.css"]
    assert "<style>" not in head


@pytest.mark.parametrize("slug", INSTALLED)
def test_the_club_colours_replace_the_same_variables_as_before(client, site_settings, slug):
    scheme = ColorSchemeFactory(
        primary="#B91C1C",
        secondary="#F59E0B",
        accent="#1e40af",
        surface="#F9FAFB",
        surface_alt="#FFFFFF",
        text_primary="#111827",
        text_muted="#6B7280",
    )
    save(site_settings, theme=slug, color_scheme=scheme)

    head = head_of(client)

    variables = re.findall(r"(--[\w-]+): ([^;]+);", head)
    assert [pair for pair in variables if not pair[0].startswith("--club-")] == [
        ("--color-primary", "#B91C1C"),
        ("--color-secondary", "#F59E0B"),
        ("--color-accent", "#1e40af"),
        ("--color-surface", "#F9FAFB"),
        ("--color-surface-alt", "#FFFFFF"),
        ("--color-text-primary", "#111827"),
        ("--color-text-muted", "#6B7280"),
    ]
    # The colours of the club win because they come after the stylesheet.
    assert head.index("main.css") < head.index("<style>")


@pytest.mark.parametrize("scheme", SAMPLE_SCHEMES.values(), ids=SAMPLE_SCHEMES)
@pytest.mark.parametrize("slug", INSTALLED)
def test_the_club_colours_bring_a_readable_text(site_settings, slug, scheme):
    mode, colours = scheme
    save(
        site_settings,
        theme=slug,
        color_scheme=ColorSchemeFactory(**colours, is_dark_mode=mode == "dark"),
    )

    css = resolver.for_settings(site_settings).scheme_css

    pages = (colours["surface"], colours["surface_alt"])
    for field in ("primary", "secondary", "accent"):
        assert css[f"--club-{field}"] == colours[field]
        assert contrast(css[f"--club-on-{field}"], colours[field]) >= TEXT_MINIMUM
        assert lowest_contrast(css[f"--club-{field}-ink"], pages) >= TEXT_MINIMUM
        assert lowest_contrast(css[f"--club-{field}-edge"], pages) >= UI_MINIMUM
    # In the header and the footer, and on the header that is always black.
    for name in ("secondary-on-primary", "accent-on-primary"):
        assert contrast(css[f"--club-{name}"], colours["primary"]) >= TEXT_MINIMUM
    assert contrast(css["--club-secondary-on-black"], "#0A0A0A") >= TEXT_MINIMUM
    # White text on a photo that the main colour veils, but does not hide.
    assert contrast(css["--club-photo-veil"], "#FFFFFF") >= 9
    # A gradient has the same text from the main colour to the accent.
    assert contrast(css["--club-on-primary"], css["--club-accent-band"]) >= TEXT_MINIMUM
    assert lowest_contrast(css["--club-border-control"], pages) >= UI_MINIMUM
    # Open, removed, about to expire, from another club.
    for state in ("success", "danger", "warning", "federated"):
        assert lowest_contrast(css[f"--club-{state}-ink"], pages) >= TEXT_MINIMUM
    # A theme that is only dark can have a club with a light page, and the other way round.
    assert css["--club-color-scheme"] == mode
    assert css["--club-text"] == colours["text_primary"]
    assert css["--club-text-muted"] == colours["text_muted"]


def test_a_state_keeps_its_colour_where_it_can_be_read():
    theme = registry.installed().themes["velocity"]

    inks = [
        resolver.ActiveTheme(theme, None, {"surface": page, "surface_alt": page}, False)
        .scheme_css["--club-success-ink"]
        for page in ("#FFFFFF", "#0A0A0A")
    ]

    assert inks[0] == resolver.STATE_INKS["success"][0]
    assert inks[1] == resolver.STATE_INKS["success"][1]


def test_a_new_theme_with_its_own_stylesheet_works(client, site_settings, make_theme):
    make_theme("sunrise", css="body { color: #111111 }")
    sync.sync()
    save(site_settings, theme="sunrise")

    assert theme_links(head_of(client)) == ["/static/css/themes/sunrise/main.css"]


def test_a_theme_that_is_off_keeps_the_look_of_its_site(client, site_settings):
    save(site_settings, theme="zen")
    Theme.objects.update(is_enabled=False)

    assert theme_links(head_of(client)) == ["/static/css/themes/zen/main.css"]


def test_a_missing_folder_does_not_stop_the_page(client, site_settings, make_theme, settings):
    make_theme("only", css="")
    sync.sync()
    save(site_settings, theme="zen")

    assert theme_links(head_of(client)) == [f"/static/css/themes/{settings.FALLBACK_THEME}/main.css"]


@pytest.mark.parametrize(
    "slug", ["missing", "", "../../base", "</style><script>", "velocity/../zen"]
)
def test_an_unknown_theme_becomes_the_fallback(client, site_settings, settings, slug, caplog):
    save(site_settings, theme=slug)
    resolver._log_once.cache_clear()

    head = head_of(client)

    fallback = settings.FALLBACK_THEME
    assert theme_links(head) == [f"/static/css/themes/{fallback}/main.css"]
    assert "<script>" not in head
    assert "is missing or has errors" in caplog.text


def test_a_theme_with_errors_becomes_the_fallback(client, site_settings, make_theme, settings):
    make_theme("good", css="")
    make_theme("bad", css="", changes={'"#C46A1B"': '"red"'})
    sync.sync()
    settings.FALLBACK_THEME = "good"
    save(site_settings, theme="bad")

    assert theme_links(head_of(client)) == ["/static/css/themes/good/main.css"]


def test_a_broken_fallback_is_looked_up_once(db, settings, monkeypatch):
    settings.FALLBACK_THEME = "looked-up-once"
    lookups = []
    monkeypatch.setattr(resolver, "finders", SimpleNamespace(find=lookups.append))

    themes = [resolver.for_settings(None).theme for _ in range(3)]

    assert themes[0].legacy_css == ""
    assert themes[0] == themes[1] == themes[2]
    assert lookups == ["css/themes/looked-up-once/main.css"]


def test_a_theme_of_values_only_waits_for_the_common_stylesheet(
    client, site_settings, make_theme, settings, caplog
):
    make_theme("good", css="")
    make_theme("values")
    sync.sync()
    settings.FALLBACK_THEME = "good"
    save(site_settings, theme="values")

    assert theme_links(head_of(client)) == ["/static/css/themes/good/main.css"]
    assert "needs the common stylesheet" in caplog.text


def test_the_problem_is_logged_once(client, site_settings, caplog):
    resolver._log_once.cache_clear()
    save(site_settings, theme="missing")

    head_of(client)
    head_of(client)

    assert caplog.text.count("'missing'") == 1


def test_a_broken_fallback_keeps_its_stylesheet(client, site_settings, make_theme, settings):
    make_theme("main", css="", changes={'"#C46A1B"': '"red"'})
    sync.sync()
    settings.FALLBACK_THEME = "main"
    save(site_settings, theme="main")

    assert theme_links(head_of(client)) == ["/static/css/themes/main/main.css"]


def test_without_any_theme_the_pages_still_answer(client, site_settings, settings):
    Theme.objects.all().delete()
    settings.FALLBACK_THEME = "nothing"
    save(site_settings, theme="missing")

    head = head_of(client)

    assert theme_links(head) == []
    assert "/static/css/base.css" in head


def test_a_template_without_request_uses_the_fallback(db, settings):
    html = Template("{% load theme_tags %}{% theme_head %}").render(Context())

    assert theme_links(html) == [f"/static/css/themes/{settings.FALLBACK_THEME}/main.css"]


# -- Colours for pages and for the app ------------------------------------------


@pytest.mark.parametrize(
    "value", ["}</styl", "url(x)", ";color:", "0F172A", "é", "#12", "&lt;", "\\3c"]
)
def test_what_is_not_a_colour_never_reaches_the_page(client, site_settings, value):
    scheme = ColorSchemeFactory(primary=value, secondary="#abc", accent="red")
    save(
        site_settings,
        color_scheme=scheme,
        pwa_name="Club",
        pwa_theme_color=value,
        pwa_background_color=value,
    )

    head = head_of(client)
    style = re.search(r"<style>(.*?)</style>", head, re.DOTALL)[1]
    app = json.loads(client.get("/manifest.json").content)

    assert "--color-primary" not in style
    assert "--color-secondary: #AABBCC;" in style
    assert "--color-accent: #FF0000;" in style
    # From the theme: the bar of the navigation and the background of the page.
    colours = resolver.for_settings(site_settings).colours
    assert f'<meta name="theme-color" content="{colours["nav-bg"]}">' in head
    assert app["theme_color"] == colours["nav-bg"]
    assert app["background_color"] == colours["bg"]


def test_the_app_keeps_the_colours_of_the_settings(client, site_settings):
    save(
        site_settings,
        pwa_name="Club",
        pwa_theme_color="#123456",
        pwa_background_color="#abcdef",
    )
    app = json.loads(client.get("/manifest.json").content)

    assert '<meta name="theme-color" content="#123456">' in head_of(client)
    assert (app["theme_color"], app["background_color"]) == ("#123456", "#abcdef")


@pytest.mark.parametrize("slug", INSTALLED)
@pytest.mark.parametrize("is_dark", [False, True])
def test_the_mode_is_one_that_the_theme_has(site_settings, slug, is_dark):
    scheme = ColorSchemeFactory(is_dark_mode=is_dark)
    active = resolver.for_settings(save(site_settings, theme=slug, color_scheme=scheme))

    assert active.mode in active.theme.modes
    assert active.colours["brand"] == scheme.colours()[active.theme.scheme["brand"]]


def test_the_theme_is_resolved_once_for_each_request(
    site_settings, django_assert_num_queries
):
    request = RequestFactory().get("/")
    first = resolver.for_request(request)

    with django_assert_num_queries(0):
        assert resolver.for_request(request) is first


def test_a_request_without_site_uses_the_fallback(site_settings, settings):
    Site.objects.all().delete()

    active = resolver.for_request(RequestFactory().get("/"))

    assert active.theme.slug == settings.FALLBACK_THEME
    assert not active.scheme


# -- Admin ----------------------------------------------------------------------


def test_the_admin_refuses_what_is_not_a_colour(site_settings):
    scheme = ColorSchemeFactory.build(primary="}{", accent="#1E40AF")
    site_settings.pwa_theme_color = "blue-ish"

    with pytest.raises(ValidationError) as caught:
        scheme.full_clean()
    assert list(caught.value.message_dict) == ["primary"]
    with pytest.raises(ValidationError) as caught:
        site_settings.clean()
    assert list(caught.value.message_dict) == ["pwa_theme_color"]


def test_the_admin_home_names_the_site_with_a_problem(client, site_settings):
    client.force_login(ClubUserFactory(is_superuser=True))
    home = reverse("wagtailadmin_home")

    assert "cannot be used now" not in client.get(home).content.decode()

    save(site_settings, theme="missing<b>")
    page = client.get(home).content.decode()

    assert "missing&lt;b&gt;” of" in page
    edit = reverse(
        "wagtailsettings:edit", args=["website", "sitesettings", site_settings.site_id]
    )
    assert f'<a href="{edit}">choose another theme</a>' in page


def test_the_notice_is_only_for_who_can_change_the_settings(client, site_settings):
    editor = ClubUserFactory()
    editor.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(editor)
    save(site_settings, theme="missing")

    response = client.get(reverse("wagtailadmin_home"))

    assert response.status_code == 200
    assert "cannot be used now" not in response.content.decode()


def test_a_theme_that_was_not_collected_does_not_stop_the_page(db, settings):
    settings.STORAGES = settings.STORAGES | {
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        }
    }

    html = Template("{% load theme_tags %}{% theme_head %}").render(Context())

    assert theme_links(html) == [f"/static/css/themes/{settings.FALLBACK_THEME}/main.css"]
