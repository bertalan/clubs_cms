"""What a partner club sends us never runs as a script on our site."""

import io
import json
import urllib.request
from datetime import timedelta
from urllib.parse import parse_qs

import nh3
import pytest
from bs4 import BeautifulSoup
from django.utils import timezone
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.factories import ExternalEventFactory, FederatedClubFactory
from apps.federation.models import ExternalEvent, FederationInfoPage, _build_event_json_ld
from apps.federation.sync.tasks import MAX_EVENTS_ANSWER, sync_club_events
from apps.federation.utils import MAX_HTML, sanitize_html

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


def test_partner_event_cannot_close_the_json_ld_script(client, active_member):
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-x"))
    event = ExternalEventFactory(
        event_name="</script><script>alert(1)</script>",
        source_club__name="</script><script>alert(2)</script>",
    )
    client.force_login(active_member)

    url = page.url + page.reverse_subpage(
        "event_detail", args=[event.source_club.short_code, event.pk]
    )
    content = client.get(url).content.decode()

    assert "application/ld+json" in content
    assert "</script><script>alert(" not in content


@pytest.fixture
def sync(monkeypatch):
    """Return a function that synchronises *club*, whose site answers *events*."""

    def run(club, events):
        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda *args, **kwargs: io.BytesIO(json.dumps({"events": events}).encode()),
        )
        sync_club_events(str(club.pk))

    return run


def _an_event(number, description):
    return {
        "id": str(number), "event_name": "Rally", "start_date": "2099-05-01T10:00:00+00:00",
        "description": description,
    }


def test_an_answer_that_is_too_long_changes_nothing(sync):
    club = FederatedClubFactory(outbound_key="pk_x", outbound_secret="sk_x")
    sync(club, [_an_event(1, "<p>Come</p>")])

    with pytest.raises(ValueError):
        sync(club, [_an_event(1, "<p>New</p>"), _an_event(2, "x" * MAX_EVENTS_ANSWER)])

    assert ExternalEvent.objects.get().description == "<p>Come</p>"
    club.refresh_from_db()
    assert club.last_error


def test_a_hundred_events_with_a_long_text_arrive(sync):
    club = FederatedClubFactory(outbound_key="pk_x", outbound_secret="sk_x")
    sync(club, [_an_event(number, "x" * 19_000) for number in range(100)])
    assert ExternalEvent.objects.count() == 100


def test_the_words_of_two_paragraphs_stay_apart_for_the_search_engines():
    event = ExternalEventFactory(description="<p>Start at nine</p><p>Lunch<br>included</p>")
    assert _build_event_json_ld(event)["description"] == "Start at nine Lunch included"


def test_sync_keeps_only_web_addresses(sync):
    club = FederatedClubFactory(outbound_key="pk_x", outbound_secret="sk_x")
    start = (timezone.now() + timedelta(days=3)).isoformat()
    links = {
        "bad": "JavaScript:alert(1)",
        "good": "https://partner.example/events/1/",
    }
    events = [
        {"id": key, "event_name": key, "start_date": start, "detail_url": link, "image_url": link}
        for key, link in links.items()
    ]
    sync(club, events)

    saved = ExternalEvent.objects.values_list("external_id", "detail_url", "image_url")
    assert set(saved) == {
        ("bad", "", ""),
        ("good", links["good"], links["good"]),
    }


@pytest.mark.parametrize("auto_import", [True, False])
def test_sync_keeps_the_decisions_of_the_staff(sync, auto_import):
    club = FederatedClubFactory(
        outbound_key="pk_x", outbound_secret="sk_x", auto_import=auto_import
    )
    event = {
        "id": "1",
        "event_name": "Old name",
        "start_date": (timezone.now() + timedelta(days=3)).isoformat(),
    }
    sync(club, [event])
    saved = ExternalEvent.objects.get()
    assert (saved.is_approved, saved.is_hidden) == (auto_import, False)

    # Staff decide the opposite of the club setting, and hide the event.
    ExternalEvent.objects.update(is_approved=not auto_import, is_hidden=True)
    sync(club, [{**event, "event_status": "EventCancelled"}])
    saved.refresh_from_db()
    assert saved.event_status == "EventCancelled"
    assert (saved.is_approved, saved.is_hidden) == (not auto_import, True)


@pytest.mark.parametrize(
    "lat, lon",
    [(95, 9.5), (45.5, 190), (45.5, None), (None, 9.5), ("north", "east"), (float("nan"), 9.5),
     (float("inf"), 9.5), ([45.5], {"lon": 9.5}), (True, 9.5), ("", "")],
)  # fmt: skip
def test_a_position_that_cannot_exist_is_no_position(sync, lat, lon):
    """The event arrives all the same, and those after it."""
    club = FederatedClubFactory(outbound_key="pk_x", outbound_secret="sk_x")
    start = (timezone.now() + timedelta(days=3)).isoformat()
    event = {"event_name": "Ride", "start_date": start}

    sync(club, [
        event | {"id": "1", "location_lat": lat, "location_lon": lon},
        event | {"id": "2", "location_lat": "45.5", "location_lon": 9.5},
    ])

    positions = ExternalEvent.objects.order_by("external_id").values_list(
        "location_lat", "location_lon"
    )
    assert list(positions) == [(None, None), (45.5, 9.5)]


# What a partner can write freely, or point at another site.
CONTENT = {
    "event_name": "Buy now",
    "description": "<p>Buy now</p>",
    "location_name": "Buy now",
    "location_address": "Buy now",
    "image_url": "https://partner.example/other.jpg",
    "detail_url": "https://other.example/",
}
# What visitors must know at once.
FACTS = {
    "start_date": "2099-05-02T10:00:00+00:00",
    "end_date": "2099-05-03T10:00:00+00:00",
    "location_lat": 45.5,
    "location_lon": 9.5,
    "event_status": "EventCancelled",
}


@pytest.fixture
def approved(sync):
    """Synchronise an event, let staff approve it, then sync it with *changes*."""

    def run(changes, auto_import=False, is_approved=True, first="<p>Come</p>"):
        club = FederatedClubFactory(
            outbound_key="pk_x", outbound_secret="sk_x", auto_import=auto_import
        )
        event = {
            "id": "1", "event_name": "Rally", "start_date": "2099-05-01T10:00:00+00:00",
            "description": first, "location_name": "Square",
            "detail_url": "https://partner.example/1/",
        }
        sync(club, [event])
        ExternalEvent.objects.update(is_approved=is_approved)
        sync(club, [{**event, **changes}])
        return ExternalEvent.objects.get()

    return run


@pytest.mark.parametrize("field", CONTENT)
def test_new_content_waits_for_a_new_approval(approved, field):
    event = approved({field: CONTENT[field]})
    assert getattr(event, field) == CONTENT[field]
    assert not event.is_approved


@pytest.mark.parametrize("changes", [{}, *({name: value} for name, value in FACTS.items())])
def test_dates_and_status_are_updated_without_a_new_approval(approved, changes):
    event = approved(changes)
    assert event.is_approved
    if "event_status" in changes:
        assert event.event_status == "EventCancelled"


@pytest.mark.parametrize(
    "description",
    [
        "<pre>\n\nline one\nline two</pre>",
        "<table><caption>Times</caption><tr><td>9:00</td></tr></table>",
        "<table><colgroup><col></colgroup><tbody><tr><td>1</td></tr></tbody>"
        "<tfoot><tr><td>2</td></tr></tfoot></table>",
    ],
    ids=["pre", "caption", "tfoot"],
)
def test_html_that_the_filter_changes_twice_keeps_its_approval(approved, description):
    """The filter gives another result when it reads its own output."""
    assert sanitize_html(sanitize_html(description)) != sanitize_html(description)
    assert approved({"description": description}, first=description).is_approved


def test_text_stored_by_an_earlier_filter_keeps_its_approval(approved, sync):
    """bleach left the entities as the partner wrote them."""
    event = approved({"description": "<p>Citt&agrave; &quot;aperta&quot;</p>"})
    ExternalEvent.objects.update(
        description="<p>Citt&agrave; &quot;aperta&quot;</p>", is_approved=True
    )
    sync(event.source_club, [{
        "id": "1", "event_name": "Rally", "start_date": "2099-05-01T10:00:00+00:00",
        "description": "<p>Citt&agrave; &quot;aperta&quot;</p>", "location_name": "Square",
        "detail_url": "https://partner.example/1/",
    }])
    event.refresh_from_db()
    assert event.description == '<p>Città "aperta"</p>'
    assert event.is_approved


LONG = f"<p>{'word ' * MAX_HTML}</p>"


def test_a_very_long_description_is_cut_before_the_filter(approved, monkeypatch):
    """The filter is slow on very long texts."""
    read = []
    clean = nh3.clean
    monkeypatch.setattr(
        nh3, "clean", lambda html, **rules: read.append(len(html)) or clean(html, **rules)
    )
    event = approved({"description": LONG}, first=LONG)

    assert read and max(read) == MAX_HTML
    assert event.description.startswith("<p>word word ")
    assert event.description.endswith("</p>")
    assert len(event.description) <= MAX_HTML + len("</p>")
    assert event.is_approved


def test_a_long_description_saved_before_the_limit_keeps_its_approval(approved, sync):
    event = approved({"description": LONG}, first=LONG)
    ExternalEvent.objects.update(description=LONG)
    sync(event.source_club, [{
        "id": "1", "event_name": "Rally", "start_date": "2099-05-01T10:00:00+00:00",
        "description": LONG, "location_name": "Square",
        "detail_url": "https://partner.example/1/",
    }])
    saved = ExternalEvent.objects.get()
    assert saved.is_approved
    assert saved.description == event.description


@pytest.mark.parametrize("is_approved", [True, False])
def test_automatic_import_never_asks_again(approved, is_approved):
    assert approved(CONTENT, auto_import=True, is_approved=is_approved).is_approved is is_approved


# ---------------------------------------------------------------------------
# Links saved by older versions
# ---------------------------------------------------------------------------


def test_a_stored_link_that_runs_code_is_not_shown(client, active_member):
    event = ExternalEventFactory(event_name="Raduno")
    ExternalEvent.objects.update(detail_url="javascript:alert(1)", image_url="data:text/html,x")
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-x"))
    search = home.add_child(instance=SearchPage(title="Search", slug="search-x"))
    client.force_login(active_member)

    for url in (
        page.url + page.reverse_subpage(
            "event_detail", args=[event.source_club.short_code, event.pk]),
        page.url + page.reverse_subpage("events_list"),
        search.url + "?q=Raduno",
    ):
        html = client.get(url).content.decode()
        assert "Raduno" in html
        assert "javascript:alert" not in html
        assert "data:text/html" not in html

    for event in (ExternalEvent.objects.get(), ExternalEvent.objects.only("event_name").get()):
        assert (event.detail_url, event.image_url) == ("", "")


# ---------------------------------------------------------------------------
# The list of the events
# ---------------------------------------------------------------------------


def test_the_page_links_keep_the_filters(client, active_member):
    home = Page.objects.get(depth=2)
    page = home.add_child(
        instance=FederationInfoPage(title="F", slug="federation-x", events_per_page=1)
    )
    club = FederatedClubFactory()
    ExternalEventFactory.create_batch(3, source_club=club, event_name="Sun & sea")
    ExternalEventFactory(event_name="Sun & sea")
    client.force_login(active_member)
    filters = {"club": club.short_code, "q": "Sun & sea"}

    html = client.get(page.url + "events/", {**filters, "page": 2}).content
    links = BeautifulSoup(html, "html.parser").select(".pagination a")

    assert [parse_qs(link["href"].removeprefix("?")) for link in links] == [
        {**{name: [value] for name, value in filters.items()}, "page": [number]}
        for number in ("1", "1", "3", "3")  # previous, the pages, next
    ]
