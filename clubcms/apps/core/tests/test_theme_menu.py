"""The theme menu of the demo sites, and the address of the theme's stylesheet."""

import re
import shutil
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.contrib.staticfiles.storage import ManifestStaticFilesStorage
from wagtail.models import Site

from apps.core.theming import registry, sync
from apps.core.theming.models import Theme
from apps.website.models import SiteSettings

from .css_page import declared

PAGE = "/en/account/login/"
STATIC = Path(django_settings.BASE_DIR) / "static"


class HashedStorage(ManifestStaticFilesStorage):
    """The addresses of a live site, without a run of collectstatic."""

    manifest_strict = False


@pytest.fixture()
def hashed_static(settings, tmp_path):
    root = tmp_path / "static"
    shutil.copytree(STATIC, root)
    settings.STATIC_ROOT = root
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": f"{__name__}.HashedStorage"},
    }
    return root


def use_theme(slug):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"theme": slug})


def html_of(client, **query):
    response = client.get(PAGE, query)
    assert response.status_code == 200
    return response.content.decode()


def theme_link(html):
    (address,) = re.findall(r'<link rel="stylesheet"[^>]* href="([^"]*/css/themes/[^"]*)">', html)
    return address


def options(html):
    menu = re.search(r'<select id="theme-switcher-select".*?</select>', html, re.S).group()
    return dict(re.findall(r'<option value="([\w-]+)"[^>]*data-stylesheet="([^"]+)"', menu))


def test_a_normal_site_has_no_theme_menu(client, db):
    html = html_of(client)

    assert "theme-switcher" not in html
    assert "clubcms_theme_preview" not in html


def test_a_demo_site_has_the_theme_menu(client, db, settings):
    settings.DEMO_SITE = True

    html = html_of(client)

    assert list(options(html)) == list(registry.installed().themes)
    assert "js/theme-switcher.js" in html


@pytest.mark.parametrize("slug", registry.installed().themes)
@pytest.mark.parametrize("part", ["label", "icon", "select", "select-wrapper::after"])
def test_no_part_of_the_menu_is_paler_than_the_footer(slug, part):
    """The colour of the footer is as light as it can be. See also SAMPLE in test_theme_contrast."""
    look = declared(f".theme-switcher__{part}", slug)

    assert look and "opacity" not in look


def test_the_menu_starts_from_the_theme_of_the_site(client, db, settings):
    settings.DEMO_SITE = True
    use_theme("zen")

    assert re.findall(r'<option value="([\w-]+)"[^>]* selected', html_of(client)) == ["zen"]


def test_the_menu_leaves_out_a_theme_without_its_own_stylesheet(
    client, db, settings, make_theme
):
    settings.DEMO_SITE = True
    settings.FALLBACK_THEME = "good"
    make_theme("good", css="")
    make_theme("values-only")
    sync.sync()
    Theme.objects.update(is_enabled=True)

    assert list(options(html_of(client))) == ["good"]


def test_the_menu_offers_only_the_themes_that_are_on(client, db, settings):
    settings.DEMO_SITE = True
    use_theme("velocity")
    Theme.objects.exclude(slug__in=["zen", "terra"]).update(is_enabled=False)

    # The theme of the site is always there: it is the one on the screen.
    assert set(options(html_of(client))) == {"zen", "terra", "velocity"}


@pytest.mark.parametrize("demo", [False, True])
def test_the_server_ignores_a_theme_asked_by_the_browser(client, db, settings, demo):
    settings.DEMO_SITE = demo
    use_theme("velocity")
    client.cookies["clubcms_theme_preview"] = "zen"
    client.cookies["theme"] = "zen"

    html = html_of(client, theme="zen", clubcms_theme_preview="zen")

    assert theme_link(html).startswith("/static/css/themes/velocity/")


def test_the_address_of_the_stylesheet_changes_with_its_content(client, db, hashed_static):
    use_theme("zen")
    before = theme_link(html_of(client))
    assert re.fullmatch(r"/static/css/themes/zen/main\.[0-9a-f]{12}\.css", before)

    (hashed_static / "css/themes/zen/main.css").write_text("body { color: red }")
    from django.contrib.staticfiles.storage import staticfiles_storage

    staticfiles_storage.hashed_files.clear()  # a new release starts new processes

    after = theme_link(html_of(client))
    assert re.fullmatch(r"/static/css/themes/zen/main\.[0-9a-f]{12}\.css", after)
    assert after != before


def test_the_menu_uses_addresses_that_exist_on_a_live_site(client, db, settings, hashed_static):
    settings.DEMO_SITE = True

    addresses = options(html_of(client))

    assert set(addresses) == set(registry.installed().themes)
    for slug, address in addresses.items():
        assert re.fullmatch(rf"/static/css/themes/{slug}/main\.[0-9a-f]{{12}}\.css", address)
