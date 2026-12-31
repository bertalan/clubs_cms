"""
Pages behind a login, a group or a password must not appear in public lists.

Wagtail checks the restriction only when it serves the page itself: a list that
shows titles and links has to filter by itself.
"""

import json
from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core import mail
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page, PageViewRestriction, Site

from apps.core.models import SearchPage
from apps.core.page_access import visible_pages
from apps.events.models import EventFavorite
from apps.factories import ClubUserFactory
from apps.places.models import PlaceIndexPage, PlacePage, RoutePage, RouteStop
from apps.places.schema import build_route_schema
from apps.website.models import (
    AboutPage,
    EventDetailPage,
    EventsPage,
    HomePage,
    NewsIndexPage,
    NewsPage,
    PartnerIndexPage,
    PartnerPage,
)
from apps.website.models.pages import EventsAreaPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

LOGIN = PageViewRestriction.LOGIN
GROUPS = PageViewRestriction.GROUPS
PASSWORD = PageViewRestriction.PASSWORD


def restrict(page, kind, group=None):
    restriction = PageViewRestriction.objects.create(
        page=page, restriction_type=kind, password="secret" if kind == PASSWORD else ""
    )
    if group:
        restriction.groups.add(group)
    return restriction


@pytest.fixture
def home(db):
    root = Page.get_first_root_node()
    home = root.add_child(instance=HomePage(title="Home", slug="rp-home"))
    Site.objects.all().delete()
    Site.objects.create(hostname="localhost", root_page=home, is_default_site=True)
    return home


@pytest.fixture
def board(db):
    return Group.objects.create(name="Board")


@pytest.fixture
def pages(home, board):
    """One public page and one page per kind of restriction, all with "Raduno"."""
    made = {}
    for name in ("public", "login", "group", "password", "section"):
        made[name] = home.add_child(
            instance=AboutPage(title=f"Raduno {name}", slug=f"rp-{name}")
        )
    made["child"] = made["section"].add_child(
        instance=AboutPage(title="Raduno child", slug="rp-child")
    )
    restrict(made["login"], LOGIN)
    restrict(made["group"], GROUPS, board)
    restrict(made["password"], PASSWORD)
    restrict(made["section"], LOGIN)
    return made


def make_event(parent, title, **kwargs):
    kwargs.setdefault("start_date", timezone.now() + timedelta(days=5))
    return parent.add_child(
        instance=EventDetailPage(title=title, slug=title.lower().replace(" ", "-"), **kwargs)
    )


@pytest.fixture
def events(home):
    index = home.add_child(instance=EventsPage(title="Events", slug="rp-events"))
    public = make_event(index, "Raduno aperto")
    private = make_event(index, "Raduno riservato")
    restrict(private, LOGIN)
    return {"index": index, "public": public, "private": private}


def request_for(user=None, path="/", session=None):
    request = RequestFactory().get(path, HTTP_HOST="localhost")
    request.user = user or AnonymousUser()
    request.session = session or {}
    return request


def names(pages):
    return {page.slug.removeprefix("rp-") for page in pages if page.title.startswith("Raduno")}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("query", ["Raduno", "Rad"])  # full text and short query
def test_search_hides_restricted_pages_from_visitors(pages, query):
    found = SearchPage._search_pages(query, "pages", request_for())[1]
    assert names(found) == {"public"}


@pytest.mark.parametrize("query", ["Raduno", "Rad"])
def test_search_finds_what_a_member_can_open(pages, board, query):
    member = ClubUserFactory()
    found = SearchPage._search_pages(query, "pages", request_for(member))[1]
    assert names(found) == {"public", "login", "section", "child"}

    member.groups.add(board)
    found = SearchPage._search_pages(query, "pages", request_for(member))[1]
    assert names(found) == {"public", "login", "section", "child", "group"}


def test_search_finds_a_page_after_its_password(pages):
    restriction = PageViewRestriction.objects.get(page=pages["password"])
    session = {PageViewRestriction.passed_view_restrictions_session_key: [restriction.pk]}
    found = SearchPage._search_pages("Raduno", "pages", request_for(session=session))[1]
    assert names(found) == {"public", "password"}


@pytest.mark.parametrize("query", ["Raduno", "Rad"])
def test_search_hides_restricted_events(events, query):
    found = SearchPage._search_pages(query, "events", request_for())[0]
    assert [e.title for e in found] == ["Raduno aperto"]


def test_search_page_does_not_show_restricted_titles(home, pages, events, client):
    search = home.add_child(instance=SearchPage(title="Search", slug="search"))
    html = client.get(search.url, {"q": "Raduno"}, HTTP_HOST="localhost").content.decode()
    assert "Raduno public" in html and "Raduno aperto" in html
    for hidden in ("login", "group", "password", "section", "child", "riservato"):
        assert f"Raduno {hidden}" not in html


def test_without_a_request_only_public_pages(pages):
    assert names(visible_pages(Page.objects.all())) == {"public"}


# ---------------------------------------------------------------------------
# Index pages, blocks and links between pages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("params", [{}, {"q": "Raduno"}])
def test_events_index(events, client, params):
    url = events["index"].url
    html = client.get(url, params, HTTP_HOST="localhost").content.decode()
    assert "Raduno aperto" in html
    assert "Raduno riservato" not in html

    client.force_login(ClubUserFactory())
    html = client.get(url, params, HTTP_HOST="localhost").content.decode()
    assert "Raduno riservato" in html


def test_upcoming_events_tag(events):
    template = Template("{% load website_tags %}{% upcoming_events 3 as e %}{{ e|join:'|' }}")
    assert template.render(Context({"request": request_for()})) == "Raduno aperto"
    assert template.render(Context({})) == "Raduno aperto"
    member = request_for(ClubUserFactory())
    assert "Raduno riservato" in template.render(Context({"request": member}))


def test_news_index_and_neighbours(home, client):
    index = home.add_child(instance=NewsIndexPage(title="News", slug="rp-news"))
    first, private, last = [
        index.add_child(instance=NewsPage(
            title=title, slug=slug, display_date=timezone.localdate()))
        for title, slug in (("Prima", "prima"), ("Riservata", "riservata"), ("Ultima", "ultima"))
    ]
    restrict(private, LOGIN)

    assert "Riservata" not in client.get(index.url, HTTP_HOST="localhost").content.decode()
    html = client.get(first.url, HTTP_HOST="localhost").content.decode()
    assert "Riservata" not in html
    assert "Ultima" in html  # the next page the visitor can open

    client.force_login(ClubUserFactory())
    assert "Riservata" in client.get(index.url, HTTP_HOST="localhost").content.decode()
    assert "Riservata" in client.get(first.url, HTTP_HOST="localhost").content.decode()


def test_about_page_children(home, client):
    about = home.add_child(instance=AboutPage(title="About", slug="rp-about"))
    about.add_child(instance=AboutPage(title="Statuto", slug="statuto"))
    private = about.add_child(instance=AboutPage(title="Verbali", slug="verbali"))
    restrict(private, LOGIN)
    html = client.get(about.url, HTTP_HOST="localhost").content.decode()
    assert "Statuto" in html
    assert "Verbali" not in html


def test_partner_lists(home, client):
    index = home.add_child(instance=PartnerIndexPage(title="Partners", slug="rp-partners"))
    index.add_child(instance=PartnerPage(title="Officina", slug="officina"))
    private = index.add_child(
        instance=PartnerPage(title="Trattativa", slug="trattativa", show_on_homepage=True)
    )
    restrict(private, LOGIN)
    html = client.get(index.url, HTTP_HOST="localhost").content.decode()
    assert "Officina" in html
    assert "Trattativa" not in html

    template = Template("{% load website_tags %}{% homepage_partners 6 as p %}{{ p|join:'|' }}")
    assert template.render(Context({"request": request_for()})) == "Officina"


def test_route_stops(home, client):
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="rp-places"))
    places = [
        index.add_child(instance=PlacePage(title=title, slug=title.lower(), live=live))
        for title, live in (("Piazza", True), ("Magazzino", True), ("Bozza", False))
    ]
    restrict(places[1], LOGIN)
    route = index.add_child(instance=RoutePage(title="Giro", slug="giro"))
    for order, place in enumerate(places):
        RouteStop.objects.create(route=route, place=place, sort_order=order)

    html = client.get(route.url, HTTP_HOST="localhost").content.decode()
    assert "Piazza" in html
    assert "Magazzino" not in html and "Bozza" not in html
    assert "Magazzino" not in json.dumps(build_route_schema(route))

    client.force_login(ClubUserFactory())
    html = client.get(route.url, HTTP_HOST="localhost").content.decode()
    assert "Magazzino" in html and "Bozza" not in html


def test_photo_upload_event_choices(events, board):
    from apps.website.forms import PhotoUploadForm

    restrict(events["public"], GROUPS, board)
    member = ClubUserFactory()
    form = PhotoUploadForm(request=request_for(member))
    assert [e.title for e in form.fields["event"].queryset] == ["Raduno riservato"]
    assert not PhotoUploadForm().fields["event"].queryset.exists()


def test_places_index_shows_members_the_places_reserved_for_them(home, client):
    index = home.add_child(instance=PlaceIndexPage(title="Places", slug="rp-places"))
    for title, live in (("Piazza", True), ("Magazzino", True), ("Bozza", False)):
        page = index.add_child(instance=PlacePage(
            title=title, slug=title.lower(), live=live, latitude="45.1", longitude="9.1"))
        if title == "Magazzino":
            restrict(page, LOGIN)

    def shown():
        context = client.get(index.url, HTTP_HOST="localhost").context
        on_map = [f["properties"]["name"] for f in json.loads(context["places_geojson"])["features"]]
        assert on_map == [place.title for place in context["places"]]
        return on_map

    assert shown() == ["Piazza"]
    client.force_login(ClubUserFactory())
    assert shown() == ["Magazzino", "Piazza"]


def test_countdown_block_hides_an_event_the_visitor_cannot_open(home, events, client):
    def shown(event):
        home.body = json.dumps([{"type": "hero_countdown", "value": {
            "event": event.pk, "title_override": "Partiamo", "show_registration_button": True}}])
        home.save()
        html = client.get(home.url, HTTP_HOST="localhost").content.decode()
        return "block-hero-countdown" in html, event.slug in html

    events["private"].location_name = "Sede segreta"
    events["private"].save()
    draft = make_event(events["index"], "Raduno bozza", live=False)
    assert shown(events["public"]) == (True, True)
    assert shown(events["private"]) == (False, False)
    assert shown(draft) == (False, False)

    client.force_login(ClubUserFactory())
    assert shown(events["private"]) == (True, True)
    assert shown(draft) == (False, False)


def test_featured_pages_block_hides_pages_the_visitor_cannot_open(home, pages, client):
    def shown(*names):
        home.body = json.dumps([{"type": "featured_pages", "value": {
            "title": "In evidenza", "columns": "3",
            "pages": [{"page": pages[name].pk} for name in names]}}])
        home.save()
        html = client.get(home.url, HTTP_HOST="localhost").content.decode()
        return "In evidenza" in html, {name for name in names if f"Raduno {name}" in html}

    assert shown("public", "login", "child") == (True, {"public"})
    assert shown("login") == (False, set())
    client.force_login(ClubUserFactory())
    assert shown("public", "login", "group") == (True, {"public", "login"})


# ---------------------------------------------------------------------------
# Calendar files, favorites, federation
# ---------------------------------------------------------------------------


def test_event_calendar_file(events, client):
    def calendar(event):
        response = client.get(event.url + "ics/", HTTP_HOST="localhost")
        return "text/calendar" in response["Content-Type"]

    assert calendar(events["public"])
    assert not calendar(events["private"])
    client.force_login(ClubUserFactory())
    assert calendar(events["private"])


def test_favorites_hide_events_restricted_later(home, events, board, client):
    area = home.add_child(instance=EventsAreaPage(title="Area", slug="rp-area"))
    past = make_event(events["index"], "Raduno passato",
                      start_date=timezone.now() - timedelta(days=5))
    member = ClubUserFactory()
    for event in (events["public"], events["private"], past):
        EventFavorite.objects.create(user=member, event=event)
    for event in (events["public"], past):
        restrict(event, GROUPS, board)
    client.force_login(member)

    html = client.get(area.url + "my-events/", HTTP_HOST="localhost").content.decode()
    assert "Raduno riservato" in html and "Raduno aperto" not in html
    html = client.get(area.url + "my-events/archive/", HTTP_HOST="localhost").content.decode()
    assert "Raduno passato" not in html


def test_personal_calendar_uses_the_rights_of_its_owner(events, board, client):
    from apps.events.views import _generate_user_token

    member = ClubUserFactory()
    for event in (events["public"], events["private"]):
        EventFavorite.objects.create(user=member, event=event)
    restrict(events["public"], GROUPS, board)
    response = client.get(
        reverse("events:my_events_ics"),
        {"uid": member.pk, "token": _generate_user_token(member)},
        HTTP_HOST="localhost",
    )
    body = response.content.decode()
    assert "Raduno riservato" in body  # login only: the token names a member
    assert "Raduno aperto" not in body


def test_restricted_news_is_not_sent_to_everybody(home):
    from apps.notifications.models import NotificationQueue
    from apps.website.models import SentNewsletter
    from apps.website.signals import on_news_page_published

    ClubUserFactory()
    index = home.add_child(instance=NewsIndexPage(title="News", slug="rp-news"))
    restrict(index, LOGIN)
    page = index.add_child(instance=NewsPage(
        title="Riservata", slug="riservata", display_date=timezone.localdate(),
        send_newsletter=True))
    on_news_page_published(NewsPage, page)
    assert not SentNewsletter.objects.exists()
    assert not NotificationQueue.objects.exists()
    assert mail.outbox == []
