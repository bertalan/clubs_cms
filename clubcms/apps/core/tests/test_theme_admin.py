"""The page of the themes in the admin, and the choice in the site settings."""

import re

import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from wagtail.models import ModelLogEntry, Site

from apps.core.theming.models import Theme
from apps.factories import ClubUserFactory
from apps.website.models import SiteSettings

ACTIONS = [
    ("themes_try", ["zen"]),
    ("themes_stop", []),
    ("themes_switch", ["zen"]),
    ("themes_choose", [1]),
]


@pytest.fixture()
def site_settings(db):
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.theme = "velocity"
    settings.save()
    return settings


def browser_of(*codenames, **fields):
    user = ClubUserFactory(**fields)
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    browser = Client()
    browser.force_login(user)
    return browser


@pytest.fixture()
def staff(site_settings):
    """Somebody who has only the permission for the themes."""
    return browser_of("access_admin", "manage_themes")


def page_of(browser):
    response = browser.get(reverse("themes_admin"))
    assert response.status_code == 200
    return response.content.decode()


def card(html, slug):
    return html.partition(f'id="theme-{slug}"')[2].partition('<li class="theme-card"')[0]


def post(browser, name, *args, **data):
    return browser.post(reverse(name, args=args), data, follow=True)


def is_on(slug):
    return Theme.objects.get(slug=slug).is_enabled


# -- Who can use it -------------------------------------------------------------


def test_the_page_is_not_public(client, site_settings):
    response = client.get(reverse("themes_admin"))

    assert response.status_code == 302
    assert "login" in response["Location"]


def test_without_the_permission_nothing_works(site_settings):
    editor = browser_of("access_admin", "change_sitesettings")

    assert editor.get(reverse("themes_admin")).status_code == 302
    for name, args in ACTIONS:
        response = editor.post(reverse(name, args=args), {"theme": "zen"})
        assert (response.status_code, response["Location"]) == (302, "/admin/"), name

    site_settings.refresh_from_db()
    assert site_settings.theme == "velocity"
    assert is_on("zen")
    assert "theme_on_trial" not in editor.session


def test_superusers_have_the_permission(site_settings):
    assert "Zen" in page_of(browser_of(is_superuser=True))


def test_the_menu_shows_the_page_only_to_who_can_use_it(site_settings, staff):
    address = reverse("themes_admin")
    editor = browser_of("access_admin", "change_sitesettings")

    assert address in staff.get("/admin/").content.decode()
    assert address not in editor.get("/admin/").content.decode()


def test_the_permission_can_be_given_to_a_group(site_settings):
    html = browser_of(is_superuser=True).get("/admin/groups/new/").content.decode()

    assert "Can manage the themes" in html


@pytest.mark.parametrize("name, args", ACTIONS)
def test_a_link_cannot_change_anything(staff, name, args):
    assert staff.get(reverse(name, args=args)).status_code == 405


# -- The page -------------------------------------------------------------------


def test_every_theme_has_a_card(staff):
    html = page_of(staff)

    for theme in Theme.objects.all():
        text = card(html, theme.slug)
        assert theme.label in text
        assert theme.definition.author in text
        assert "<svg" in text


def test_the_header_has_the_title_of_the_page(staff):
    response = staff.get(reverse("themes_admin"))

    assert [str(item["label"]) for item in response.context["breadcrumbs_items"]] == [
        "Home",
        "Themes",
    ]


def test_a_card_says_if_the_theme_is_light_or_dark(staff):
    html = page_of(staff)

    assert "Light" in card(html, "velocity") and "Dark" not in card(html, "velocity")
    assert "Dark" in card(html, "clubs") and "Light" not in card(html, "clubs")
    assert "Light, Dark" in card(html, "zen")


def test_a_card_says_the_state_and_offers_what_can_be_done(staff):
    Theme.objects.filter(slug="terra").update(is_enabled=False)
    html = page_of(staff)

    used, on, off = card(html, "velocity"), card(html, "zen"), card(html, "terra")

    assert "In use" in used and "Switch off" not in used
    assert "Switch off" in on and "Switch on" not in on
    assert "Switch on" in off and "Switch off" not in off
    for text in (used, on, off):
        assert "Try" in text


def test_a_theme_that_cannot_be_used_says_why(staff):
    Theme.objects.filter(slug="zen").update(is_missing=True)
    Theme.objects.filter(slug="terra").update(errors=["tokens.light.bg: <b>wrong</b>"])
    html = page_of(staff)

    missing, broken = card(html, "zen"), card(html, "terra")

    assert "no longer on the server" in missing
    assert "tokens.light.bg: &lt;b&gt;wrong&lt;/b&gt;" in broken
    for text in (missing, broken):
        assert "Try" not in text and "Switch on" not in text


def test_the_page_works_when_the_theme_of_the_site_is_gone(staff, site_settings):
    SiteSettings.objects.update(theme="removed<b>")

    html = page_of(staff)

    assert "removed&lt;b&gt;" in html
    assert "removed<b>" not in html
    assert "cannot be used now" in html


def test_the_forms_work_with_their_own_token(staff):
    """What a browser without JavaScript sends."""
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = staff.cookies
    form = re.search(
        r'<form[^>]*action="([^"]*zen/switch/)".*?</form>', page_of(strict), re.S
    )
    fields = dict(re.findall(r'name="([\w-]+)" value="([^"]*)"', form.group()))

    strict.post(form.group(1), {"on": fields["on"]})
    assert is_on("zen")
    strict.post(form.group(1), fields)
    assert not is_on("zen")


# -- On and off -----------------------------------------------------------------


def test_a_theme_goes_off_and_on(staff):
    post(staff, "themes_switch", "zen", on="")
    assert not is_on("zen")

    post(staff, "themes_switch", "zen", on="1")
    assert is_on("zen")
    assert ModelLogEntry.objects.filter(object_id=Theme.objects.get(slug="zen").pk).count() == 2


def test_the_history_of_the_site_shows_who_changed_a_theme(staff, site_settings):
    post(staff, "themes_switch", "zen", on="")
    post(staff, "themes_choose", site_settings.site_id, theme="terra")

    entries = ModelLogEntry.objects.filter(action="wagtail.edit")
    report = browser_of(is_superuser=True).get(reverse("wagtailadmin_reports:site_history"))

    assert {entry.content_type.model for entry in entries} == {"theme", "sitesettings"}
    assert all(entry.user for entry in entries)
    assert report.status_code == 200
    assert "Zen" in report.content.decode()


def test_the_theme_in_use_cannot_go_off(staff):
    response = post(staff, "themes_switch", "velocity", on="")

    assert is_on("velocity")
    assert "choose another theme" in response.content.decode()


def test_the_theme_of_another_site_cannot_go_off(staff):
    home = Site.objects.get(is_default_site=True).root_page
    second = Site.objects.create(hostname="second.example", root_page=home)
    SiteSettings.objects.update_or_create(site=second, defaults={"theme": "zen"})

    response = post(staff, "themes_switch", "zen", on="")

    assert is_on("zen")
    assert "second.example" in response.content.decode()


def test_a_theme_that_cannot_be_used_does_not_go_on(staff):
    Theme.objects.filter(slug="zen").update(is_missing=True, is_enabled=False)

    post(staff, "themes_switch", "zen", on="1")

    assert not is_on("zen")


@pytest.mark.parametrize("name", ["themes_try", "themes_switch"])
def test_an_unknown_theme_is_not_found(staff, name):
    assert post(staff, name, "nothing").status_code == 404


# -- The theme of the site ------------------------------------------------------


def test_the_theme_of_the_site_changes_at_once(staff, client, site_settings):
    post(staff, "themes_choose", site_settings.site_id, theme="zen")

    site_settings.refresh_from_db()
    assert site_settings.theme == "zen"
    assert "/css/themes/zen/main.css" in client.get("/en/account/login/").content.decode()
    # The theme before can go off now.
    post(staff, "themes_switch", "velocity", on="")
    assert not is_on("velocity")


@pytest.mark.parametrize("slug", ["terra", "nothing", ""])
def test_only_a_theme_that_is_on_can_be_chosen(staff, site_settings, slug):
    Theme.objects.filter(slug="terra").update(is_enabled=False)

    post(staff, "themes_choose", site_settings.site_id, theme=slug)

    site_settings.refresh_from_db()
    assert site_settings.theme == "velocity"


def test_the_page_offers_only_the_themes_that_are_on(staff):
    Theme.objects.exclude(slug__in=["zen", "velocity"]).update(is_enabled=False)

    choices = re.search(r'<select name="theme".*?</select>', page_of(staff), re.S).group()

    assert set(re.findall(r'value="([\w-]+)"', choices)) == {"zen", "velocity"}


# -- Site settings --------------------------------------------------------------


@pytest.fixture()
def admin(site_settings):
    return browser_of(is_superuser=True)


def settings_url(site_settings):
    return reverse(
        "wagtailsettings:edit", args=["website", "sitesettings", site_settings.site_id]
    )


def save_settings(admin, site_settings, **values):
    """Send the form as the browser does: what is there, with some changes."""
    form = admin.get(settings_url(site_settings)).context["form"]
    data = {
        name: value
        for name in form.fields
        if (value := form[name].value()) not in (None, False)
    }
    return admin.post(settings_url(site_settings), data | values, follow=True)


def choices_in_settings(admin, site_settings):
    form = admin.get(settings_url(site_settings)).context["form"]
    return {slug for slug, _ in form.fields["theme"].choices}


def test_the_settings_offer_only_the_themes_that_are_on(admin, site_settings):
    Theme.objects.exclude(slug__in=["zen", "velocity"]).update(is_enabled=False)

    assert choices_in_settings(admin, site_settings) == {"zen", "velocity"}

    save_settings(admin, site_settings, theme="zen")
    site_settings.refresh_from_db()
    assert site_settings.theme == "zen"


def test_a_theme_that_is_off_cannot_be_chosen_in_the_settings(admin, site_settings):
    Theme.objects.filter(slug="zen").update(is_enabled=False)

    response = save_settings(admin, site_settings, theme="zen")

    assert "could not be saved" in response.content.decode()
    site_settings.refresh_from_db()
    assert site_settings.theme == "velocity"


@pytest.mark.parametrize("slug", ["zen", "removed"])
def test_the_settings_keep_a_theme_that_cannot_be_chosen_any_more(admin, site_settings, slug):
    """Saving another tab must not change the look of the site."""
    Theme.objects.filter(slug="zen").update(is_enabled=False)
    SiteSettings.objects.update(theme=slug)

    assert slug in choices_in_settings(admin, site_settings)
    save_settings(admin, site_settings, tagline="New words")

    site_settings.refresh_from_db()
    assert (site_settings.theme, site_settings.tagline) == (slug, "New words")
