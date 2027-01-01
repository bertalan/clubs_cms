"""On the real pages, titles, texts, rows, fields and buttons do not touch each other."""

import re

import pytest
from wagtail.models import Page as WagtailPage

from apps.core.tests.css_page import Page
from apps.core.tests.test_theme_contrast import every_theme
from apps.factories import ClubUserFactory, ContactPageFactory, FederatedClubFactory
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, add_helpers

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

TITLES = ("h1", "h2", "h3")
CONTROLS = ("input", "select", "textarea", "button")
SIDES = ("top", "right", "bottom", "left")
# Which of the values of ``margin`` is the one of each side, by how many they are.
SHORTHAND = {1: (0, 0, 0, 0), 2: (0, 1, 0, 1), 3: (0, 1, 2, 1), 4: (0, 1, 2, 3)}
NOT_DRAWN = "script, style, template, [hidden], input[type=hidden]"


def is_block(element):
    """What must have space around it: a title, a text, a row, a group or a button."""
    classes = " ".join(element.get("class", []))
    return (
        element.name in (*TITLES, "p", "form", "fieldset", "section", "header", "dl")
        or "btn" in classes.split()
        or "form-group" in classes.split()
        or re.search(r"field(-row)?\b", classes)
        or "geocoder" in classes
    )


def edges(page, element, kind):
    """The four values of ``margin`` or ``padding``, as the browser decides them."""
    found = dict.fromkeys(SIDES, "0")
    for name, value in page.style(element).items():
        value = page.filled(element, value) or "0"
        if name == kind:
            parts = re.findall(r"(?:[^\s(]|\((?:[^()]|\([^()]*\))*\))+", value)
            for side, place in zip(SIDES, SHORTHAND[len(parts)], strict=True):
                found[side] = parts[place]
        elif name.startswith(f"{kind}-") and name.rpartition("-")[2] in SIDES:
            found[name.rpartition("-")[2]] = value
    return found


def drawn(element):
    return [
        child
        for child in element.find_all(True, recursive=False)
        if child not in element.select(NOT_DRAWN)
    ]


def has_space(page, element, side):
    """On that side, also with the space of the last (or first) thing inside it."""
    # The space inside a control is inside its border.
    control = element.name in CONTROLS or "btn" in element.get("class", [])
    kinds = ("margin",) if control else ("margin", "padding")
    if any(not re.match(r"0\D*$", edges(page, element, kind)[side]) for kind in kinds):
        return True
    inside = drawn(element)
    if control or not inside or element.name in (*TITLES, "p"):
        return False
    return has_space(page, inside[0 if side == "top" else -1], side)


def has_a_gap(page, element):
    """It makes the space itself, or what is inside it goes from left to right."""
    if "flex" not in (display := page.property(element, "display") or "") and display != "grid":
        return False
    return bool(
        page.property(element, "gap")
        or ("flex" in display and page.property(element, "flex-direction") != "column")
    )


def touching(page):
    """Each pair of neighbours without space between them."""
    found = []
    for parent in page.soup.main.find_all(True):
        if parent.find_parent(hidden=True) or parent.has_attr("hidden"):
            continue
        if has_a_gap(page, parent):
            continue
        inside = drawn(parent)
        for above, below in zip(inside, inside[1:], strict=False):
            if not (is_block(above) and is_block(below)):
                continue
            if not has_space(page, above, "bottom") and not has_space(page, below, "top"):
                names = [
                    f"{one.name}.{'.'.join(one.get('class', []))} "
                    f"{one.get_text(' ', strip=True)[:25]!r}"
                    for one in (above, below)
                ]
                found.append(" | ".join(names))
    return found


@pytest.fixture
def home():
    return WagtailPage.objects.get(depth=2)


@pytest.fixture
def member(client):
    member = ClubUserFactory(username="mario", aid_available=True, aid_location_city="Lecco")
    AidPrivacySettings.objects.create(user=member)
    client.force_login(member)
    return member


@pytest.fixture
def area(home):
    return home.add_child(instance=MembersAreaPage(title="Members", slug="members-x"))


@pytest.fixture
def look(client):
    """The pairs that touch on the page at an address, in a theme."""

    def look(address, theme, *parts):
        response = client.get(address)
        assert response.status_code == 200
        page = Page(theme, "light", response.content.decode())
        assert page.soup.main.h1
        for part in parts:
            assert page.soup.main.select(part), part
        return touching(page)

    return look


@every_theme
def test_the_contact_page(look, switch, slug):
    # Without the address of the club there is no form.
    switch(email="club@example.org")

    assert look(ContactPageFactory().url, slug, ".page-contact__field-row") == []


@every_theme
def test_the_open_help_form(look, home, slug):
    page = home.add_child(instance=MutualAidPage(title="Mutual aid", slug="ask-for-help", enable_federation=True))
    add_helpers(3, city="Lecco", position=LECCO)
    FederatedClubFactory(is_approved=True, aid_areas=[{"area": "Lecco", "members": 3}])

    assert look(
        page.url + page.reverse_subpage("ask_for_help"),
        slug,
        ".page-contact__field-row",
        ".aid-partners",
    ) == []


@every_theme
@pytest.mark.parametrize("address", ["profile/", "privacy/", "aid/", "notifications/preferences/"])
def test_the_pages_of_the_member(look, area, member, address, slug):
    assert look(area.url + address, slug, "form") == []


@every_theme
def test_the_page_with_the_data_of_the_member(look, area, member, monkeypatch, slug):
    """It opens after the password."""
    asks = "apps.members.views_data.raise_if_reauthentication_required"
    monkeypatch.setattr(asks, lambda request, app: None)

    assert look(area.url + "data/", slug, "form") == []


@every_theme
def test_the_help_page_without_the_function(look, area, member, switch, slug):
    switch(mutual_aid_enabled=False)

    assert look(area.url + "aid/", slug, ".request-detail-info") == []


@every_theme
@pytest.mark.parametrize("name", ["page-privacy", "page-notification-prefs"])
def test_the_title_of_a_group_is_inside_its_box(slug, name):
    """A browser draws a legend on the edge of its box, above the space inside it."""
    page = Page(
        slug,
        "light",
        f"""<html><body><main><fieldset class="{name}__fieldset">
        <legend class="{name}__legend">Visibility</legend><p>Text</p></fieldset></main></body></html>""",
    )

    assert page.property(page.soup.legend, "float") == "left"
    assert page.property(page.soup.legend, "width") == "100%"
    assert page.property(page.soup.p, "clear") == "both"
    assert has_space(page, page.soup.fieldset, "top")
