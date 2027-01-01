"""
Shared pytest fixtures for the ClubCMS project.

Place this file at ``apps/conftest.py`` so that every test module under
``apps/`` can use these fixtures without explicit imports.

All fixtures that touch the database are implicitly compatible with
``@pytest.mark.django_db`` -- callers must apply that marker on their
own tests (or use ``pytestmark = pytest.mark.django_db`` at module level).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.test import override_settings
from django.utils.translation import deactivate, trans_real
from wagtail.contrib.settings.registry import registry as settings_registry

from apps.core.theming import resolver
from apps.factories import (
    ClubUserFactory,
    ColorSchemeFactory,
    FooterFactory,
    FooterMenuItemFactory,
    FooterSocialLinkFactory,
    NavbarFactory,
    NavbarItemFactory,
    ProductFactory,
)
from apps.suite_groups import group, keep


def pytest_addoption(parser):
    parser.addoption("--group", type=group, help="run one part of the tests, for example 3/8")


def pytest_collection_modifyitems(config, items):
    # Without a path in apps/ this file loads too late for its option to exist.
    chosen = config.getoption("--group", default=None)
    if chosen:
        items[:], others = keep(items, *chosen)
        config.hook.pytest_deselected(items=others)


@pytest.fixture(scope="session", autouse=True)
def temporary_media_root(tmp_path_factory):
    """Keep every file written by the tests out of the real media folders."""
    with override_settings(
        MEDIA_ROOT=tmp_path_factory.mktemp("media"),
        PRIVATE_MEDIA_ROOT=tmp_path_factory.mktemp("private_media"),
    ):
        yield


@pytest.fixture(autouse=True)
def default_language():
    """Drop the language that a request leaves active in the thread."""
    yield
    deactivate()


@pytest.fixture()
def run_jobs(db):
    """A function that does the jobs waiting for the worker, and returns how many they were."""
    from django.utils.module_loading import import_string
    from django_q.models import OrmQ

    def run():
        jobs = list(OrmQ.objects.order_by("pk"))
        for job in jobs:
            job.delete()
            import_string(job.task["func"])(*job.task["args"], **job.task["kwargs"])
        return len(jobs)

    return run


@pytest.fixture()
def in_threads(db):
    """
    Run functions at the same time, each with its own connection.

    What they write is committed, the test must delete it, also through
    ``in_threads``. Never replace ``db`` with the database blocker: without
    a test that asks for ``db``, pytest-django keeps the real database.

    The settings of the site are the exception: the first page that reads them
    creates the row, so the fixture deletes the new ones.
    """
    kept = {
        model: list(model.objects.values_list("pk", flat=True))
        for model in settings_registry
    }

    def delete_new_settings():
        for model, keys in kept.items():
            model.objects.exclude(pk__in=keys).delete()

    def run(*functions):
        def work(function):
            try:
                return function()
            finally:
                connection.close()

        with ThreadPoolExecutor(len(functions)) as pool:
            return list(pool.map(work, functions))

    yield run
    run(delete_new_settings)


# ---------------------------------------------------------------------------
# The functions of the site
# ---------------------------------------------------------------------------


@pytest.fixture()
def switch(db):
    """Switch functions of the site on or off: ``switch(newsletter_enabled=True)``."""
    from wagtail.models import Site

    from apps.website.models import SiteSettings

    def set_switches(**switches):
        site = Site.objects.get(is_default_site=True)
        SiteSettings.objects.update_or_create(site=site, defaults=switches)

    return set_switches


@pytest.fixture()
def all_functions_on(switch):
    """The site of a club that uses everything: on a new one they are off."""
    from apps.website import functions

    switch(**dict.fromkeys(functions.ALL, True))


@pytest.fixture()
def admin_menu_urls(admin_client):
    """A function that returns the addresses in the menu of the admin."""
    from django.urls import reverse
    from wagtail.admin.menu import admin_menu

    def read():
        request = admin_client.get(reverse("wagtailadmin_home")).wsgi_request
        items = admin_menu.menu_items_for_request(request)
        menus = [item.menu for item in items if hasattr(item, "menu")]
        return [item.url for menu in menus for item in menu.menu_items_for_request(request)]

    return read


# ---------------------------------------------------------------------------
# User fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def user_factory(db):
    """
    Factory fixture that returns the ``ClubUserFactory`` callable.

    Usage::

        def test_something(user_factory):
            user = user_factory(username="rider1", email="rider1@example.com")
            assert user.pk is not None
    """
    return ClubUserFactory


@pytest.fixture()
def active_member(db):
    """
    A ``ClubUser`` whose membership is valid (expiry 365 days in the future)
    and who owns a full-privilege ``Product``.
    """
    product = ProductFactory(
        name="Full Membership",
        slug="full-membership",
        grants_upload=True,
        grants_events=True,
        grants_discount=True,
        discount_percent=15,
    )
    user = ClubUserFactory(
        username="active_member",
        first_name="Active",
        last_name="Member",
        membership_date=date.today() - timedelta(days=30),
        membership_expiry=date.today() + timedelta(days=365),
        card_number="CARD-001",
    )
    user.products.add(product)
    return user


@pytest.fixture()
def inactive_user(db):
    """
    A ``ClubUser`` with **no** membership data at all.

    ``inactive_user.is_active_member`` is ``False``.
    """
    return ClubUserFactory(
        username="inactive_user",
        first_name="Inactive",
        last_name="User",
        membership_date=None,
        membership_expiry=None,
        card_number=None,
    )


@pytest.fixture()
def staff_user(db):
    """
    A ``ClubUser`` with ``is_staff=True`` for admin/Wagtail access tests.
    """
    return ClubUserFactory(
        username="staff_user",
        first_name="Staff",
        last_name="Admin",
        is_staff=True,
    )


# ---------------------------------------------------------------------------
# Product fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def product_factory(db):
    """
    Factory fixture that returns the ``ProductFactory`` callable.

    Usage::

        def test_product(product_factory):
            prod = product_factory(name="Gold", price=Decimal("99.00"))
            assert prod.is_active is True
    """
    return ProductFactory


# ---------------------------------------------------------------------------
# Navbar fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def navbar_with_items(db):
    """
    A ``Navbar`` with three ``NavbarItem`` children already attached.

    Returns the ``Navbar`` instance.  Access items via
    ``navbar.items.all()``.
    """
    navbar = NavbarFactory(name="Main Navigation", show_search=True)

    NavbarItemFactory(navbar=navbar, label="Home", link_url="/", sort_order=0)
    NavbarItemFactory(navbar=navbar, label="About", link_url="/about/", sort_order=1)
    NavbarItemFactory(
        navbar=navbar,
        label="Join Us",
        link_url="https://example.com/join",
        open_new_tab=True,
        is_cta=True,
        sort_order=2,
    )

    return navbar


# ---------------------------------------------------------------------------
# Theme fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def make_theme(tmp_path, settings):
    """
    Write a theme and return its folder. Only these themes are installed.

    ``changes`` replaces text in the manifest of the starter theme and ``add``
    goes after it. With ``css`` the theme has a stylesheet of the old kind, so
    a site can use it already.
    """
    root, static = tmp_path / "themes", tmp_path / "static"
    root.mkdir()
    static.mkdir()
    settings.THEME_DIRS = [root]
    settings.STATICFILES_DIRS = [static, *settings.STATICFILES_DIRS]
    resolver._log_once.cache_clear()

    def make(slug="sample", changes=None, add="", css=None, parent=root):
        text = (resolver.STARTER / "theme.toml").read_text()
        text = text.replace('"starter"', f'"{slug}"')
        for old, new in (changes or {}).items():
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        if css is not None:
            path = f"css/themes/{slug}/main.css"
            (static / path).parent.mkdir(parents=True)
            (static / path).write_text(css)
            add += f'\n[migration]\nstack = "legacy"\nlegacy_css = "{path}"\n'
        folder = Path(parent) / slug
        folder.mkdir(parents=True)
        (folder / "theme.toml").write_text(text + add)
        (folder / "README.md").write_text("Author, licence, idea.")
        return folder

    yield make
    resolver._log_once.cache_clear()


# ---------------------------------------------------------------------------
# Translation fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def add_translations(monkeypatch):
    """
    Add translations to a catalog for one test.

    For strings that are not in the catalogs yet, or to keep a test free from
    the wording of the catalogs.
    """

    def add(language, messages):
        catalog = trans_real.translation(language)._catalog._catalogs[0]
        for source, text in messages.items():
            monkeypatch.setitem(catalog, source, text)

    return add
