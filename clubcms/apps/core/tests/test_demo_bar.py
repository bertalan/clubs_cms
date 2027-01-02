"""What every page of a demo site says about the next reload, and the note about the data."""

import re
from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Site

from apps.core.demo import automatic
from apps.core.tests.css_page import declared
from apps.factories import ClubUserFactory
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db

UNKNOWN = "Everything you write can be deleted at any time."


@pytest.fixture(autouse=True)
def demo(settings):
    settings.DEMO_SITE = True
    settings.DEMO_RESET_MINUTES = 30
    return settings


@pytest.fixture()
def editor():
    from django.contrib.auth.models import Permission

    user = ClubUserFactory(is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="access_admin"))
    return user


@pytest.fixture()
def next_run(monkeypatch):
    moment = timezone.make_aware(datetime(2027, 1, 20, 14, 30))
    monkeypatch.setattr(automatic, "next_run", lambda: moment)
    return moment


def bar(client, url="/en/account/login/"):
    page = client.get(url).text
    found = re.search(r'<aside class="demo-bar".*?</aside>', page, re.S)
    return found[0] if found else ""


def test_the_bar_says_when_without_javascript(client, next_run):
    html = bar(client)

    assert "Everything you write is deleted at 14:30 CET." in html
    assert reverse("demo_privacy") in html
    # For demo-countdown.js, which says the last text when the time is over
    assert 'data-demo-next="2027-01-20T14:30:00+01:00"' in html
    assert f'data-late="{UNKNOWN}"' in html


def test_large_letters_do_not_make_the_page_wider_than_a_phone():
    """The link to the code and the menu of the themes go on more lines."""
    code, menu = declared(".demo-bar__code", "velocity"), declared(".theme-switcher", "velocity")

    assert code["display"] == "inline-block"
    assert "white-space" not in code
    assert menu["flex-wrap"] == "wrap"
    assert declared(".theme-switcher__select", "velocity")["max-width"] == "100%"


def test_a_screen_reader_does_not_speak_every_minute(client, next_run):
    html = bar(client)

    assert "aria-live" not in html and "role=" not in html


def test_the_bar_comes_after_the_skip_link_and_before_the_header(client, next_run):
    page = client.get("/en/account/login/").text

    assert page.index('class="skip-link"') < page.index('class="demo-bar"') < page.index("<header>")


def test_the_bar_promises_nothing_that_nobody_can_keep(client):
    """Before the first reload by hand, or when the worker does not run."""
    assert UNKNOWN in bar(client)
    assert "data-demo-next" not in bar(client)


def test_the_bar_links_the_code_of_the_site(client):
    """The ribbon in the corner shows only where it does not cover the menu."""
    assert "Fork me on GitHub" not in bar(client)
    SiteSettings.objects.update_or_create(
        site=Site.objects.get(is_default_site=True),
        defaults={"github_url": "https://github.com/club/site"},
    )

    html = bar(client)

    assert 'href="https://github.com/club/site"' in html
    assert '<i class="fa-brands fa-github" aria-hidden="true"></i>Fork me on GitHub</a>' in html


def test_other_sites_have_no_bar_and_no_note(demo, client, next_run):
    demo.DEMO_SITE = False

    page = client.get("/en/account/login/").text

    assert "demo-bar" not in page and "demo-countdown.js" not in page
    assert client.get(reverse("demo_privacy")).status_code == 404


# ── The note about the data ────────────────────────────────────────────────


def test_the_note_says_when_the_data_go(client, next_run):
    page = client.get(reverse("demo_privacy")).text

    assert "Every 30 minutes the site deletes everything" in page
    assert "It stays until the person who runs this site" not in page


def test_the_note_does_not_promise_a_time_that_is_not_known(client):
    page = client.get(reverse("demo_privacy")).text

    assert "It stays until the person who runs this site" in page
    assert "Every 30 minutes" not in page


@pytest.mark.parametrize(
    "contact, shown",
    [
        ("demo@example.com", "demo [at] example [dot] com"),
        ("https://example.com/me", '<a href="https://example.com/me"'),
        ("<b>Club</b>", "&lt;b&gt;Club&lt;/b&gt;"),
        ("", "has not given a contact yet"),
    ],
)
def test_the_note_says_whom_to_ask(demo, client, contact, shown):
    demo.DEMO_CONTACT = contact

    assert shown in client.get(reverse("demo_privacy")).text


# ── The admin ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("contact, is_missing", [("", True), ("demo@example.com", False)])
def test_the_panel_reminds_of_the_contact(demo, client, contact, is_missing):
    demo.DEMO_CONTACT = contact
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    page = client.get(reverse("wagtailadmin_home")).text

    assert ("Set DEMO_CONTACT in the environment" in page) == is_missing


def test_who_works_in_the_admin_sees_the_countdown_too(client, next_run, editor):
    client.force_login(editor)

    page = client.get(reverse("wagtailadmin_home")).text

    assert page.count("data-demo-next") == 1
    assert "DEMO_CONTACT" not in page and reverse("reload_demo") not in page


def test_the_superuser_sees_one_countdown(client):
    """Also on the page of the reload, which says what is wrong instead of a time."""
    automatic.arm()
    from apps.core.demo import reload

    reload._note("9b1d3f0a-0000-4000-8000-000000000001", reload.State.DONE)
    assert timezone.now() < automatic.next_run() < timezone.now() + timedelta(minutes=31)
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    for name in ("wagtailadmin_home", "reload_demo"):
        assert client.get(reverse(name)).text.count("data-demo-next") == 1
