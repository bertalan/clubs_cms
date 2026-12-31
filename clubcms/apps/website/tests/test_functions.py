"""The functions that start switched off, and the sites that already use them."""

from importlib import import_module

import pytest
from django.apps import apps
from django.core.cache import cache
from django.template import Context, Template
from django.template.loader import render_to_string
from django.urls import reverse
from wagtail.models import Page, Site

from apps.core.page_access import visible_pages
from apps.factories import (
    ClubUserFactory,
    FooterFactory,
    FooterMenuItemFactory,
    NavbarFactory,
    NavbarItemFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.federation.models import FederatedClub, FederationInfoPage
from apps.mutual_aid.models import AidRequest, MutualAidPage
from apps.website import functions
from apps.website.models import HomePage, NewsletterPage, PaymentSettings, SiteSettings

pytestmark = pytest.mark.django_db

SLUGS = {
    functions.NEWSLETTER: "newsletter",
    functions.MUTUAL_AID: "mutual-aid",
    functions.FEDERATION: "federazione",
}


@pytest.fixture
def pages():
    """The home page and the page of each function."""
    cache.clear()
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="functions-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    types = {
        functions.NEWSLETTER: NewsletterPage,
        functions.MUTUAL_AID: MutualAidPage,
        functions.FEDERATION: FederationInfoPage,
    }
    return {
        function: home.add_child(
            instance=page_type(title=f"Page of {function}", slug=SLUGS[function])
        )
        for function, page_type in types.items()
    }


def the_settings():
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


# ---------------------------------------------------------------------------
# A new site, and a site that comes from an older version
# ---------------------------------------------------------------------------


def test_on_a_new_site_everything_is_off():
    site_settings = the_settings()

    assert [getattr(site_settings, name) for name in functions.ALL] == [False] * 3
    assert PaymentSettings.for_site(site_settings.site).available_providers == []


def upgrade():
    migration = import_module("apps.website.migrations.0054_keep_the_used_functions")
    migration.keep_the_used_functions(apps, None)
    site_settings = the_settings()
    return {name for name in functions.ALL if getattr(site_settings, name)}


def a_partner():
    return FederatedClub.objects.create(
        name="Partner", short_code="PRT", base_url="https://partner.example"
    )


def a_help_request():
    AidRequest.objects.create(
        helper=ClubUserFactory(), requester_name="Ada", issue_type="other"
    )


@pytest.mark.parametrize(
    "use, function",
    [
        (NewsletterSubscriptionFactory, functions.NEWSLETTER),
        (NewsletterFactory, functions.NEWSLETTER),
        (a_help_request, functions.MUTUAL_AID),
        (lambda: ClubUserFactory(aid_available=True), functions.MUTUAL_AID),
        (a_partner, functions.FEDERATION),
    ],
)
def test_the_upgrade_keeps_on_what_the_site_uses(monkeypatch, use, function):
    monkeypatch.setenv("FEDERATION_ENABLED", "True")
    use()

    assert upgrade() == {function}


def test_the_upgrade_of_an_empty_site_switches_nothing_on(monkeypatch):
    monkeypatch.setenv("FEDERATION_ENABLED", "True")
    ClubUserFactory()

    assert upgrade() == set()


def test_the_upgrade_does_not_open_an_exchange_that_the_server_kept_closed(monkeypatch):
    monkeypatch.delenv("FEDERATION_ENABLED", raising=False)
    a_partner()

    assert upgrade() == set()


def test_the_upgrade_keeps_a_page_that_visitors_could_open(pages, capsys):
    """Except the one about the partners: its switch opens also the API, which was closed."""
    assert upgrade() == {functions.NEWSLETTER, functions.MUTUAL_AID}

    (line,) = capsys.readouterr().out.strip().splitlines()
    assert pages[functions.FEDERATION].title in line
    assert "Exchange with other clubs" in line


def test_the_upgrade_does_not_count_a_draft(pages, capsys):
    Page.objects.filter(pk__in=[page.pk for page in pages.values()]).update(live=False)

    assert upgrade() == set()
    assert capsys.readouterr().out == ""


def test_the_upgrade_says_nothing_about_an_exchange_that_stays_on(pages, monkeypatch, capsys):
    monkeypatch.setenv("FEDERATION_ENABLED", "True")
    a_partner()

    assert upgrade() == set(functions.ALL)
    assert capsys.readouterr().out == ""


def test_the_upgrade_keeps_the_other_settings_and_reaches_every_site():
    first = the_settings()
    first.site_name = "Moto Club"
    first.save()
    second = Site.objects.create(hostname="second.example", root_page_id=first.site.root_page_id)
    NewsletterSubscriptionFactory()

    upgrade()

    assert the_settings().site_name == "Moto Club"
    assert SiteSettings.objects.get(site=second).newsletter_enabled


def test_beside_each_switch_there_is_the_advice(admin_client):
    advice = "Ask the club&#x27;s own adviser before switching it on."
    site = Site.objects.get(is_default_site=True)

    for name, times in (("sitesettings", 3), ("paymentsettings", 4)):
        url = reverse("wagtailsettings:edit", args=["website", name, site.pk])
        assert admin_client.get(url).content.decode().count(advice) == times


# ---------------------------------------------------------------------------
# What leads to the page of a function
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("function", functions.ALL)
def test_the_page_of_a_function_that_is_off_does_not_exist(
    client, pages, switch, all_functions_on, active_member, function
):
    page = pages[function]
    client.force_login(active_member)
    assert client.get(page.url).status_code == 200
    assert page in [found.specific for found in visible_pages(Page.objects.all())]
    assert page.slug in client.get("/sitemap.xml").content.decode()

    switch(**{function: False})
    cache.clear()

    assert client.get(page.url).status_code == 404
    assert page not in [found.specific for found in visible_pages(Page.objects.all())]
    assert page.slug not in client.get("/sitemap.xml").content.decode()


def test_the_editor_still_sees_the_preview(pages, rf):
    page = pages[functions.NEWSLETTER]

    assert page.make_preview_request().status_code == 200


@pytest.mark.parametrize("function", functions.ALL)
def test_menu_and_footer_have_no_link_to_a_function_that_is_off(
    client, pages, switch, all_functions_on, function
):
    page = pages[function]
    navbar, footer = NavbarFactory(), FooterFactory()
    services = NavbarItemFactory(navbar=navbar, label="Our services", link_url="")
    NavbarItemFactory(navbar=navbar, parent=services, link_page=page)
    NavbarItemFactory(navbar=navbar, label="By hand", link_url=f"/{page.slug}/")
    NavbarItemFactory(navbar=navbar, label="Somewhere else", link_url="/other/")
    FooterMenuItemFactory(footer=footer, link_page=page)
    switch(navbar=navbar, footer=footer)
    html = client.get("/en/").content.decode()
    assert page.title in html and "Our services" in html and "By hand" in html

    switch(**{function: False})

    html = client.get("/en/").content.decode()
    assert page.title not in html
    assert page.url not in html
    assert "Our services" not in html and "By hand" not in html
    assert "Somewhere else" in html


@pytest.mark.parametrize(
    "block, value",
    [
        ("card", lambda page: {"link_page": page, "link_text": "Go"}),
        ("cards_grid", lambda page: {"cards": [{"link_page": page, "link_text": "Go"}]}),
        ("cta", lambda page: {"button_link": page, "button_text": "Go"}),
        ("hero_banner", lambda page: {"cta_link": page, "cta_text": "Go"}),
        (
            "hero_banner",
            lambda page: {"secondary_cta_link": page, "secondary_cta_text": "Go"},
        ),
        ("hero_slider", lambda page: {"slides": [{"cta_link": page, "cta_text": "Go"}]}),
        ("hero_video", lambda page: {"cta_link": page, "cta_text": "Go"}),
        ("pricing_table", lambda page: {"plans": [{"cta_link": page, "cta_text": "Go"}]}),
    ],
)
def test_the_button_of_a_block_does_not_lead_to_a_function_that_is_off(
    pages, switch, block, value
):
    page = pages[functions.NEWSLETTER]
    template = f"website/blocks/{block}_block.html"
    assert page.url not in render_to_string(template, {"self": value(page)})

    switch(newsletter_enabled=True)

    assert page.url in render_to_string(template, {"self": value(page)})


def test_the_buttons_of_the_home_page_do_not_lead_to_a_function_that_is_off(
    client, pages, switch
):
    home = pages[functions.NEWSLETTER].get_parent().specific
    home.primary_cta_text, home.primary_cta_link = "Go", pages[functions.NEWSLETTER]
    home.secondary_cta_text, home.secondary_cta_link = "Help", pages[functions.MUTUAL_AID]
    home.save()
    html = client.get(home.url).content.decode()
    assert pages[functions.NEWSLETTER].url not in html
    assert pages[functions.MUTUAL_AID].url not in html

    switch(newsletter_enabled=True, mutual_aid_enabled=True)

    html = client.get(home.url).content.decode()
    assert pages[functions.NEWSLETTER].url in html
    assert pages[functions.MUTUAL_AID].url in html


def test_a_link_by_slug_is_empty_when_the_function_is_off(pages, switch):
    template = Template("{% load seo_tags %}{% localized_slugurl 'mutual-aid' %}")
    assert template.render(Context()) == ""

    switch(mutual_aid_enabled=True)

    assert template.render(Context()) == pages[functions.MUTUAL_AID].url
