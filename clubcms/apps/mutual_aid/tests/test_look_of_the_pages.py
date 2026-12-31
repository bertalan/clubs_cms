"""What the stylesheets do to the pages of roadside help."""

import pytest
from bs4 import BeautifulSoup
from wagtail.models import Page as WagtailPage

from apps.core.tests.css_page import CSS, Page
from apps.core.tests.test_theme_contrast import every_mode, every_theme, unreadable
from apps.factories import ClubUserFactory
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_who_sees_helpers import NEXT_YEAR

ROW = """<html><body><div class="geocoder"><button aria-expanded="false">By hand</button>
<div class="geocoder__manual-row"{}><input></div></div></body></html>"""
ERRORS = """<html><body><div class="{} alert alert--error">
<svg class="alert__icon"></svg><p>Please correct the errors below.</p></div></body></html>"""


def display(page, selector):
    element = page.soup.select_one(selector)
    return page.property(element, "display")


@pytest.mark.django_db
@every_theme
def test_the_button_for_the_position_has_words_where_it_is_wide(
    slug, client, all_functions_on
):
    aid_page = WagtailPage.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="look")
    )
    client.force_login(ClubUserFactory(membership_expiry=NEXT_YEAR))
    button = BeautifulSoup(client.get(aid_page.url).content, "html.parser").select_one(
        "#aid-locate-btn"
    )
    html = f"<html><body>{button}</body></html>"

    words = button.select_one(".aid-search__locate-text").get_text(strip=True)
    assert button["aria-label"] == words == "Use my position"
    assert display(Page(slug, "light", html, width=360), ".aid-search__locate-text") != "none"
    assert display(Page(slug, "light", html), ".aid-search__locate-text") == "none"


@every_theme
def test_the_coordinates_by_hand_can_be_hidden(slug):
    for width in (360, 1280):
        hidden = Page(slug, "light", ROW.format(" hidden"), width=width)
        shown = Page(slug, "light", ROW.format(""), width=width)
        assert display(hidden, ".geocoder__manual-row") == "none"
        assert display(shown, ".geocoder__manual-row") == "grid"


def test_the_coordinates_by_hand_can_be_hidden_in_the_admin():
    assert ".geocoder__manual-row[hidden]" in (CSS / "admin_geocoder.css").read_text()


@every_theme
@every_mode
@pytest.mark.parametrize("name", ["account-profile", "privacy", "notification-prefs"])
def test_the_box_of_the_errors_is_a_box(slug, mode, name):
    page = Page(slug, mode, ERRORS.format(f"page-{name}__alert"))
    box = page.soup.select_one(".alert")

    assert page.property(box, "background")
    assert "solid" in page.property(box, "border")
    assert unreadable(page) == ""
