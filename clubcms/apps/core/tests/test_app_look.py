"""The installed app and the page without a connection look like the site."""

import json
from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from wagtail.models import Site

from apps.core.theming import resolver
from apps.core.theming.automatic import DARK, LIGHT
from apps.factories import ColorSchemeFactory
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db

PAGE = "/en/account/login/"


@pytest.fixture()
def site_settings():
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


def save(site_settings, **values):
    """The installed app exists when it has a name."""
    SiteSettings.objects.filter(pk=site_settings.pk).update(pwa_name="Club", **values)
    return SiteSettings.objects.get(pk=site_settings.pk)


def page_of(client, address=PAGE):
    return BeautifulSoup(client.get(address).content, "html.parser")


def bars(client):
    metas = page_of(client).head.find_all("meta", attrs={"name": "theme-color"})
    return {meta.get("media", ""): meta["content"] for meta in metas}


def manifest(client):
    return json.loads(client.get("/manifest.json").content)


def worker(client):
    return client.get("/sw.js").content.decode()


# -- The colours ------------------------------------------------------------------


@pytest.mark.parametrize("slug", ["velocity", "terra", "tricolore"])
@pytest.mark.parametrize("appearance", ["light", "dark"])
def test_the_app_of_a_new_site_has_the_colours_of_its_theme(
    client, site_settings, slug, appearance
):
    colours = resolver.for_settings(
        save(site_settings, theme=slug, appearance=appearance)
    ).colours
    app = manifest(client)

    assert app["theme_color"] == colours["nav-bg"]
    assert app["background_color"] == colours["bg"]
    assert bars(client) == {"": colours["nav-bg"]}


def test_the_browser_bar_follows_the_device(client, site_settings):
    active = resolver.for_settings(save(site_settings, theme="tricolore", appearance="auto"))
    light, dark = active.colours["nav-bg"], active.dark_version.colours["nav-bg"]

    assert light != dark
    assert bars(client) == {LIGHT: light, DARK: dark}


def test_a_chosen_colour_is_the_same_on_every_device(client, site_settings):
    save(site_settings, theme="tricolore", appearance="auto", pwa_theme_color="#123456")

    assert bars(client) == {"": "#123456"}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (("#0F172A", "#FFFFFF"), ("", "")),
        (("#0f172a", "#ffffff"), ("", "")),
        (("#123456", "#ABCDEF"), ("#123456", "#ABCDEF")),
    ],
)
def test_the_colours_that_nobody_chose_are_forgotten(site_settings, before, after):
    save(site_settings, pwa_theme_color=before[0], pwa_background_color=before[1])
    migration = import_module("apps.website.migrations.0068_app_colours_of_the_theme")

    migration.forget_the_first_values(apps, None)

    site_settings.refresh_from_db()
    assert (site_settings.pwa_theme_color, site_settings.pwa_background_color) == after


# -- Without a connection ---------------------------------------------------------


@pytest.mark.parametrize("slug", ["zen", "tricolore"])
def test_the_offline_page_has_the_theme_of_the_site(client, site_settings, slug):
    save(site_settings, theme=slug, appearance="light")
    page = page_of(client, "/offline/")

    assert page.head.select_one(f'link[href*="css/themes/{slug}/main"]')
    assert "dark-mode" not in page.html.get("class", [])


def test_the_offline_page_of_a_dark_site_is_dark(client, site_settings):
    save(site_settings, theme="zen", appearance="dark")

    assert "dark-mode" in page_of(client, "/offline/").html["class"]


def test_the_offline_page_follows_the_device(client, site_settings):
    save(site_settings, theme="zen", appearance="auto")
    page = page_of(client, "/offline/")

    assert page.head.select_one('link[href*="css/base.auto"]')
    assert page.head.select_one('link[href*="css/themes/zen/main.auto"]')


def test_the_phone_keeps_the_look_of_the_offline_page(client, site_settings):
    """Without a connection the stylesheets cannot arrive."""
    save(site_settings, theme="terra", appearance="light")
    links = page_of(client, "/offline/").head.select('link[rel="stylesheet"]')

    assert len(links) == 2
    for link in links:
        assert json.dumps(link["href"]) in worker(client)


def test_a_new_look_reaches_the_phones(client, site_settings):
    """A browser fetches the offline page again only when the worker changes."""
    save(site_settings, theme="terra", appearance="light")
    first = worker(client)
    assert worker(client) == first

    save(site_settings, color_scheme=ColorSchemeFactory(primary="#7A1F2B"))
    assert worker(client) != first


@pytest.mark.parametrize("change", [{"appearance": "dark"}, {"pwa_theme_color": "#123456"}])
def test_what_is_only_in_the_page_reaches_the_phones_too(client, site_settings, change):
    """Light and dark have the same stylesheets, and the browser bar is in none of them."""
    save(site_settings, theme="zen", appearance="light")
    first = worker(client)

    save(site_settings, **change)
    assert worker(client) != first
