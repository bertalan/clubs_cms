"""A theme on trial: only the person who tries it sees it, in one browser."""

import json
import re

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from wagtail.models import Site
from wagtail.users.models import UserProfile

from apps.core.theming.models import Theme
from apps.factories import ClubUserFactory
from apps.website.models import SiteSettings

PUBLIC = "/en/account/password/reset/"


@pytest.fixture()
def tester(db):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"theme": "velocity"})
    user = ClubUserFactory()
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "manage_themes"])
    )
    return user


@pytest.fixture()
def staff(tester):
    """The browser where the theme is on trial."""
    browser = Client()
    browser.force_login(tester)
    return browser


def html_of(browser, url=PUBLIC):
    response = browser.get(url, follow=True)
    assert response.status_code == 200
    return response.content.decode()


def theme_on(browser):
    (slug,) = re.findall(r"/static/css/themes/([\w-]+)/main\.css", html_of(browser))
    return slug


def bar_on(browser):
    return re.search(r'<aside class="theme-trial".*?</aside>', html_of(browser), re.S)


def try_theme(browser, slug, **data):
    return browser.post(reverse("themes_try", args=[slug]), data)


@pytest.mark.parametrize("language, home", [("it", "/it/"), ("pt-pt", "/")])
def test_the_trial_opens_the_site_in_the_language_of_the_admin(
    staff, tester, language, home
):
    """Not in the one of the browser. The admin has languages that the site has not."""
    UserProfile.objects.create(user=tester, preferred_language=language)

    response = try_theme(staff, "zen")

    assert (response.status_code, response["Location"]) == (302, home)
    assert theme_on(staff) == "zen"


def test_another_trial_goes_back_to_the_page_the_person_was_on(staff):
    try_theme(staff, "zen")
    page = PUBLIC + "?a=1&b=2"
    bar = BeautifulSoup(html_of(staff, page), "html.parser").select_one(".theme-trial")
    themes = staff.get(bar.a["href"])
    form = BeautifulSoup(themes.content, "html.parser").select_one(
        f'form[action="{reverse("themes_try", args=["terra"])}"]'
    )

    response = try_theme(staff, "terra", next=form.select_one("[name=next]")["value"])

    assert (response.status_code, response["Location"]) == (302, page)
    assert theme_on(staff) == "terra"


def test_nobody_else_sees_the_trial(staff, tester):
    try_theme(staff, "zen")
    visitor, same_person = Client(), Client()
    same_person.force_login(tester)

    assert theme_on(visitor) == "velocity"
    assert theme_on(same_person) == "velocity"
    assert not bar_on(visitor)
    assert not bar_on(same_person)


def test_the_page_says_that_it_is_a_trial_and_how_to_stop(staff):
    assert not bar_on(staff)
    try_theme(staff, "zen")

    bar = bar_on(staff).group()

    assert "“Zen”" in bar
    assert f'action="{reverse("themes_stop")}"' in bar
    assert "csrfmiddlewaretoken" in bar
    assert f'value="{PUBLIC}"' in bar


def test_to_stop_goes_back_to_the_same_page(staff):
    try_theme(staff, "zen")

    response = staff.post(reverse("themes_stop"), {"next": PUBLIC})

    assert (response.status_code, response["Location"]) == (302, PUBLIC)
    assert theme_on(staff) == "velocity"
    assert not bar_on(staff)


@pytest.mark.parametrize("address", ["https://evil.example/", "//evil.example/", "#top", "page/", ""])
def test_to_try_and_to_stop_never_leave_the_site(staff, address):
    assert try_theme(staff, "zen", next=address)["Location"] == "/en/"

    response = staff.post(reverse("themes_stop"), {"next": address})

    assert response["Location"] == reverse("themes_admin")


def test_a_theme_that_is_off_can_be_tried(staff):
    Theme.objects.filter(slug="zen").update(is_enabled=False)

    try_theme(staff, "zen")

    assert theme_on(staff) == "zen"
    assert not Theme.objects.get(slug="zen").is_enabled


def test_a_theme_that_cannot_be_used_is_not_tried(staff):
    Theme.objects.filter(slug="zen").update(is_missing=True)

    response = try_theme(staff, "zen")

    assert response["Location"] == reverse("themes_admin")
    assert theme_on(staff) == "velocity"


def test_the_trial_ends_if_the_theme_disappears(staff):
    try_theme(staff, "zen")
    Theme.objects.filter(slug="zen").update(is_missing=True)

    assert theme_on(staff) == "velocity"
    assert not bar_on(staff)


def test_the_trial_ends_with_the_permission(staff, tester):
    try_theme(staff, "zen")
    tester.user_permissions.remove(Permission.objects.get(codename="manage_themes"))

    assert theme_on(staff) == "velocity"
    assert not bar_on(staff)


def test_the_trial_ends_when_a_theme_is_chosen(staff):
    try_theme(staff, "zen")
    site = Site.objects.get(is_default_site=True)

    staff.post(reverse("themes_choose", args=[site.pk]), {"theme": "terra"})

    assert theme_on(staff) == "terra"
    assert not bar_on(staff)


def test_the_installed_app_keeps_the_colours_of_the_site(staff):
    SiteSettings.objects.update(pwa_name="Club")
    before = json.loads(staff.get("/manifest.json").content)
    try_theme(staff, "zen")

    assert json.loads(staff.get("/manifest.json").content) == before


def test_the_menu_of_the_demo_does_not_replace_the_trial(staff, settings):
    settings.DEMO_SITE = True
    page = reverse("demo_privacy")  # a demo site closes the page of the password
    assert "theme-switcher.js" in html_of(staff, page)

    try_theme(staff, "zen")

    assert "theme-switcher.js" not in html_of(staff, page)


def test_a_proxy_cannot_give_the_trial_to_others(staff):
    try_theme(staff, "zen")

    assert "Cookie" in staff.get(PUBLIC)["Vary"]
