"""On the real pages, titles, texts, rows, fields and buttons do not touch each other."""

import re

import pytest
from django.utils import timezone
from wagtail.models import Page as WagtailPage

from apps.core.tests.css_page import Page
from apps.core.tests.test_theme_contrast import every_theme
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    EventPageFactory,
    FederatedClubFactory,
    ImageFactory,
)
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, add_helpers
from apps.notifications.models import NotificationQueue, NotificationsPage
from apps.places.models import PlaceIndexPage, PlacePage, RoutePage
from apps.website.models import GalleryPage, NewsPage, PartnerPage, PhotoTag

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


def all_around(page, element, kind="padding"):
    """It has space on the four sides."""
    return not [side for side, value in edges(page, element, kind).items() if re.match(r"0\D*$", value)]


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
def test_the_members_area_of_who_has_not_logged_in(client, look, area, slug):
    assert look(area.url, slug, ".page-members-area__actions .btn") == []

    page = Page(slug, "light", client.get(area.url).text)
    [content] = page.soup.main.select(".page-members-area")
    assert edges(page, content, "padding")["top"] == "4rem"
    assert edges(page, content, "padding")["bottom"] == "4rem"
    # Two buttons, side by side or one under the other.
    assert has_a_gap(page, content.select_one(".page-members-area__actions"))
    # The title looks like the ones of the other pages.
    gallery = Page(
        slug,
        "light",
        '<main><header class="page-gallery__header"><h1 class="page-gallery__title">A</h1></header></main>',
    )
    for part, name in (("header", "text-align"), ("title", "font-weight"), ("title", "text-transform")):
        assert page.property(content.select_one(f".page-members-area__{part}"), name) == (
            gallery.property(gallery.soup.select_one(f".page-gallery__{part}"), name)
        )


@every_theme
def test_the_line_of_the_footer_is_far_from_the_last_link(client, slug):
    page = Page(slug, "light", client.get(ContactPageFactory().url).text)

    assert edges(page, page.soup.select_one(".site-footer__bottom"), "margin")["top"] != "0"


@pytest.fixture
def helpers(client, home, active_member):
    """The page that lists them, open to an active member who is one of them."""
    active_member.aid_available = True
    active_member.save()
    client.force_login(active_member)
    add_helpers(3, city="Lecco", position=LECCO)
    return home.add_child(instance=MutualAidPage(title="Mutual aid", slug="helpers-x"))


@every_theme
@pytest.mark.parametrize("answer", ["not yet", "yes"])
def test_the_helpers(look, helpers, active_member, answer, slug):
    """With the question to who offers help, and with the answer already given."""
    if answer == "yes":
        active_member.aid_open_since = timezone.localdate()
        active_member.save()

    assert look(helpers.url, slug, ".aid-open-requests p") == []


@every_theme
def test_the_title_of_the_helpers_is_far_from_the_path(client, helpers, slug):
    """The path of the page ("Home / Mutual aid") is just above."""
    page = Page(slug, "light", client.get(helpers.url).content.decode())
    [content] = page.soup.main.select(".page-mutual-aid")

    assert edges(page, content, "padding")["top"] == "4rem"


def space_above(page, content):
    """What the page and its header put over the first line, without the cover photo."""
    header = content.select_one("header")
    return [edges(page, one, "padding")["top"] for one in (content, header)]


@every_theme
def test_without_a_photo_the_title_is_far_from_the_path(client, home, slug):
    """An event, a news and a partner start like the other pages."""
    event = EventPageFactory()
    news = home.add_child(instance=NewsPage(title="News", slug="a-news"))
    partner = home.add_child(instance=PartnerPage(title="Partner", slug="a-partner"))

    for address, name in (
        (event.url, ".page-event-detail"),
        (news.url, ".page-news-detail"),
        (partner.url, ".page-partner"),
    ):
        page = Page(slug, "light", client.get(address).content.decode())
        [content] = page.soup.main.select(name)
        assert sorted(space_above(page, content)) == ["0", "4rem"], name


@every_theme
def test_a_cover_photo_stays_under_the_path(client, slug):
    event = EventPageFactory(cover_image=ImageFactory())
    page = Page(slug, "light", client.get(event.url).content.decode())

    assert page.soup.main.select_one(".page-event-detail__cover")
    assert space_above(page, page.soup.main.select_one(".page-event-detail")) == ["0", "0"]


@every_theme
def test_the_choices_of_the_notifications_are_inside_their_box(client, area, member, slug):
    page = Page(slug, "light", client.get(area.url + "notifications/preferences/").content.decode())
    fields = page.soup.main.select(".page-notification-prefs__field")

    assert fields
    for field in fields:
        assert all_around(page, field)


@every_theme
def test_a_notice_has_space_around_its_icon_and_its_text(client, home, member, slug):
    NotificationQueue.objects.create(
        recipient=member, channel="push", status="sent", title="A new ride", sent_at=timezone.now()
    )
    notices = home.add_child(instance=NotificationsPage(title="Notices", slug="notices-x"))

    page = Page(slug, "light", client.get(notices.url).text)
    [panel] = page.soup.main.select(".page-notification-history__panel")
    [badge] = page.soup.main.select(".page-notification-history__channel-badge")

    assert all_around(page, panel)
    assert page.property(panel, "gap")
    # The icon is a square, also where the icon is alone on its line.
    assert page.property(badge, "width") == page.property(badge, "height") == "2.5rem"


@every_theme
def test_the_tags_of_the_photos_are_inside_their_box(client, home, active_member, slug):
    PhotoTag.objects.create(name="Ride", slug="ride")
    gallery = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery-x"))
    client.force_login(active_member)

    page = Page(slug, "light", client.get(gallery.url + "upload/").text)
    [box] = page.soup.main.select("fieldset")

    assert box.select("input[type=checkbox]")
    assert all_around(page, box)

    PhotoTag.objects.all().delete()
    empty = Page(slug, "light", client.get(gallery.url + "upload/").text)
    assert not empty.soup.main.select("fieldset")


@pytest.fixture
def places(home):
    """The list of the places, one of them and a route, without a cover photo."""
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="places-x"))
    place = index.add_child(
        instance=PlacePage(title="Garage", slug="garage", place_type="clubhouse", latitude="45.8", longitude="9.4")
    )
    route = index.add_child(instance=RoutePage(title="Ride", slug="ride"))
    return index, place, route


@every_theme
def test_the_pages_of_the_places_start_like_the_others(client, places, slug):
    index, place, route = places

    page = Page(slug, "light", client.get(index.url).text)
    assert edges(page, page.soup.main.select_one(".page-places"), "padding")["top"] == "4rem"
    for one, name in ((place, ".page-place-detail"), (route, ".page-route-detail")):
        page = Page(slug, "light", client.get(one.url).text)
        assert sorted(space_above(page, page.soup.main.select_one(name))) == ["0", "4rem"], name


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
