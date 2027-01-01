"""The address search: the site asks Nominatim, never the browser. No test uses the network."""

import base64
import json
import logging
import pickle
from datetime import UTC, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.core import addresses
from apps.core.locks import ADDRESS_TURN
from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory

pytestmark = pytest.mark.django_db

SEARCH = "Via Borgo Palazzo 22, Bergamo"
ROAD = {
    "lat": "45.6950000",
    "lon": "9.6860000",
    "display_name": "Via Borgo Palazzo, Bergamo, Lombardia, 24125, Italia",
    "address": {"road": "Via Borgo Palazzo", "city": "Bergamo", "postcode": "24125"},
    "place_id": 1,
    "licence": "Data © OpenStreetMap contributors, ODbL 1.0.",
    "boundingbox": ["45.69", "45.70", "9.68", "9.69"],
}
VILLAGE = {
    "lat": "46.1",
    "lon": "9.9",
    "display_name": "Schilpario, Bergamo, Lombardia, Italia",
    "address": {"village": "Schilpario", "county": "Bergamo"},
}

# For "Lecco" the service answers with the province first, then with the town.
PROVINCE = {
    "lat": "45.9005485",
    "lon": "9.4120248",
    "addresstype": "county",
    "name": "Lecco",
    "display_name": "Lecco, Lombardia, Italia",
    "address": {"county": "Lecco", "region": "Lombardia", "country": "Italia"},
}
TOWN = {
    "lat": "45.8553764",
    "lon": "9.3896050",
    "addresstype": "city",
    "name": "Lecco",
    "display_name": "Lecco, Lombardia, 23900, Italia",
    "address": {"city": "Lecco", "county": "Lecco", "region": "Lombardia"},
}


class FakeNominatim:
    """Answers like nominatim.openstreetmap.org, and counts the requests."""

    def __init__(self):
        self.requests = []
        self.answers = {"/search": [ROAD, VILLAGE], "/reverse": ROAD}
        self.response = None  # in place of an answer
        self.on_request = lambda: None

    def __call__(self, request):
        self.requests.append(request)
        self.on_request()
        if isinstance(self.response, Exception):
            raise self.response
        return self.response or httpx.Response(200, json=self.answers[request.url.path])


class Clock:
    """``time`` for the module: the test does not wait."""

    def __init__(self):
        self.now = 1_800_000_000.0
        self.slept = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def nominatim(monkeypatch):
    fake = FakeNominatim()
    client = httpx.Client
    monkeypatch.setattr(
        addresses.httpx,
        "Client",
        lambda **options: client(transport=httpx.MockTransport(fake), **options),
    )
    cache.clear()
    return fake


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(addresses, "time", clock)
    return clock


@pytest.fixture()
def member(client, all_functions_on):
    member = ClubUserFactory()
    client.force_login(member)
    return member


def ask(client, **fields):
    return client.post(reverse("address_search"), {"language": "en", **fields})


# ── What the browser receives ────────────────────────────────────────────


def test_the_places_of_a_text(client, member):
    answer = ask(client, q=SEARCH)

    assert answer.status_code == 200
    assert answer.json() == {
        "places": [
            {"label": ROAD["display_name"], "city": "Bergamo", "lat": 45.695, "lng": 9.686},
            {"label": VILLAGE["display_name"], "city": "Schilpario", "lat": 46.1, "lng": 9.9},
        ],
        "message": "2 places found. Choose one from the list.",
    }


def test_the_place_at_a_position(client, member, nominatim):
    answer = ask(client, lat="45.695012", lng="9.686034")

    assert [place["city"] for place in answer.json()["places"]] == ["Bergamo"]
    [request] = nominatim.requests
    assert request.url.path == "/reverse"
    # About 100 metres: the name of the town needs no more.
    asked = parse_qs(request.url.query.decode())
    assert (asked["lat"], asked["lon"]) == (["45.695"], ["9.686"])


def test_what_is_said_when_nothing_is_found(client, member, nominatim):
    nominatim.answers = {"/search": [], "/reverse": {"error": "Unable to geocode"}}

    for fields in ({"q": "Xyzzy"}, {"lat": "0", "lng": "0"}):
        answer = ask(client, **fields).json()
        assert answer["places"] == []
        assert answer["message"] == "No place found. Check the text, or write only the town."


def test_a_text_that_the_service_does_not_accept_is_not_found(client, member, nominatim):
    nominatim.response = httpx.Response(400, json={"error": "Nothing to search for."})

    assert "No place found" in ask(client, q=",,,").json()["message"]
    nominatim.response = None
    assert ask(client, q=SEARCH).json()["places"]


def test_a_province_with_the_name_of_its_town_has_that_town_and_comes_after_it(
    client, member, nominatim
):
    nominatim.answers["/search"] = [PROVINCE, TOWN, VILLAGE]

    places = ask(client, q="Lecco").json()["places"]

    assert [(place["city"], place["lat"]) for place in places] == [
        ("Lecco", 45.8553764),
        ("Schilpario", 46.1),
        ("Lecco", 45.9005485),
    ]


@pytest.mark.parametrize(
    "area",
    [
        {"addresstype": "county", "name": "Sud Sardegna"},
        {"addresstype": "road", "name": "Lecco"},
        {"addresstype": "county"},
    ],
)
def test_a_place_without_a_town_has_no_town(client, member, nominatim, area):
    """Only the name of a town that is in the same answer is surely a town."""
    unnamed = {key: value for key, value in PROVINCE.items() if key != "name"}
    nominatim.answers["/search"] = [unnamed | area, TOWN]

    places = ask(client, q="Lecco").json()["places"]

    assert [place["city"] for place in places] == ["", "Lecco"]


def test_one_place_is_named_in_the_message(client, member, nominatim):
    nominatim.answers["/search"] = [VILLAGE]

    message = ask(client, q="Schilpario").json()["message"]

    assert message == "Place found: Schilpario, Bergamo, Lombardia, Italia"


@pytest.mark.parametrize(
    "language, sent, message",
    [("it", "it", "Nessun luogo"), ("en", "en", "No place"), ("pl", "en", "No place")],
)
def test_the_answer_is_in_the_language_of_the_page(
    client, member, nominatim, add_translations, language, sent, message
):
    source = "No place found. Check the text, or write only the town."
    add_translations("it", {source: "Nessun luogo trovato"})
    nominatim.answers["/search"] = []

    answer = ask(client, q=SEARCH, language=language).json()

    assert answer["message"].startswith(message)
    [request] = nominatim.requests
    assert parse_qs(request.url.query.decode())["accept-language"] == [sent]


@pytest.mark.parametrize(
    "fields",
    [{}, {"q": ""}, {"q": " a  "}, {"lat": "91", "lng": "9"}, {"lat": "x", "lng": "9"},
     {"lat": "nan", "lng": "nan"}, {"lat": "45"}],
)  # fmt: skip
def test_a_search_without_words_or_position_goes_nowhere(client, member, nominatim, fields):
    answer = ask(client, **fields)

    assert answer.status_code == 400
    assert answer.json() == {"places": [], "message": "Write at least 3 letters."}
    assert nominatim.requests == []


def test_a_long_text_is_cut(client, member, nominatim):
    ask(client, q="a" * 5000)

    assert len(parse_qs(nominatim.requests[0].url.query.decode())["q"][0]) == 200


# ── Who can ask ──────────────────────────────────────────────────────────


def test_a_visitor_cannot_use_it(client, all_functions_on, nominatim):
    answer = ask(client, q=SEARCH)

    assert answer.status_code == 403
    assert answer.json()["message"] == "Log in to search for an address."
    assert nominatim.requests == []


def test_without_roadside_help_only_who_enters_the_admin(client, admin_client, nominatim):
    client = Client()
    client.force_login(ClubUserFactory())

    assert ask(client, q=SEARCH).status_code == 403
    assert nominatim.requests == []
    assert ask(admin_client, q=SEARCH).status_code == 200


def test_it_takes_only_a_form_of_the_site(member, nominatim):
    """No link and no other site can make somebody search."""
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(member)

    refused = ask(strict, q=SEARCH)
    assert refused.status_code == 403
    # The script tells an expired form from the other answers by this
    assert refused["Content-Type"].startswith("text/html")
    assert strict.get(reverse("address_search"), {"q": SEARCH}).status_code == 405
    assert nominatim.requests == []


def test_nothing_in_the_request_chooses_the_address(client, member, nominatim):
    client.post(
        reverse("address_search"),
        {"q": "https://evil.example/", "url": "https://evil.example/", "host": "evil.example",
         "email": "a@b.c", "format": "xml", "limit": "50"},
        headers={"x-forwarded-host": "evil.example"},
    )  # fmt: skip

    [request] = nominatim.requests
    assert (request.url.scheme, request.url.host, request.url.path) == (
        "https", "nominatim.openstreetmap.org", "/search",
    )  # fmt: skip
    asked = parse_qs(request.url.query.decode())
    assert asked == {
        "q": ["https://evil.example/"],
        "limit": ["5"],
        "format": ["jsonv2"],
        "addressdetails": ["1"],
        "accept-language": ["en"],
    }


# ── The rules of the service ─────────────────────────────────────────────


def test_the_service_learns_which_site_asks_and_not_who(client, member, nominatim, settings):
    settings.WAGTAILADMIN_BASE_URL = "https://motò.example"

    client.post(
        reverse("address_search"),
        {"q": SEARCH},
        headers={"user-agent": "Firefox of Ada", "x-real-ip": "203.0.113.9"},
    )

    [request] = nominatim.requests
    assert request.headers["user-agent"] == "ClubCMS (https://mot%C3%B2.example)"
    sent = " ".join([str(request.url), *request.headers.values()])
    assert not any(word in sent for word in ("Ada", "203.0.113.9", member.username, "@"))
    assert "cookie" not in request.headers


def test_a_repeated_search_does_not_leave_the_site(client, member, nominatim):
    first = ask(client, q=SEARCH).json()
    client.force_login(ClubUserFactory())

    assert ask(client, q=f"  {SEARCH.upper()} ").json() == first
    assert len(nominatim.requests) == 1
    # Each language has its own names
    ask(client, q=SEARCH, language="de")
    assert len(nominatim.requests) == 2


def saved():
    """The table of the cache as somebody with the database reads it: key, value, expiry."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT cache_key, value, expires FROM django_cache")
        return {
            key: (pickle.loads(base64.b64decode(value)), expires)
            for key, value, expires in cursor.fetchall()
        }


def test_a_position_leaves_nothing_in_the_cache(client, member, nominatim):
    """A hash is no secret: all the positions of a region are tried in a moment."""
    keys = []
    for lat, lng in (("45.695123", "9.686123"), ("41.902782", "12.496366")):
        cache.clear()
        assert ask(client, lat=lat, lng=lng).json()["places"]
        rows = saved()
        keys.append(set(rows))
        for trace in ("Bergamo", "45.69", "9.68", lat[:5], lng[:5]):
            assert trace not in repr(rows)

    assert keys[0] == keys[1]


def test_the_key_of_a_text_needs_the_secret_of_the_site(nominatim, settings):
    addresses.find("Via Segreta 5", "en")
    assert "segreta" not in " ".join(saved()).lower()

    settings.SECRET_KEY = "the secret of another site"
    addresses.find("Via Segreta 5", "en")

    assert len(nominatim.requests) == 2


def test_a_text_is_kept_for_a_day(nominatim):
    addresses.find(SEARCH, "en")

    [expires] = [expires for value, expires in saved().values() if "Bergamo" in repr(value)]
    left = expires.replace(tzinfo=UTC) - timezone.now()
    assert timedelta(hours=23) < left <= timedelta(days=1)


def test_the_expired_answers_are_deleted_at_night(nominatim):
    """By itself the cache deletes an old row only when somebody asks for it again."""
    addresses.find(SEARCH, "en")
    with connection.cursor() as cursor:
        cursor.execute("UPDATE django_cache SET expires = now() - interval '1 hour'")
    cache.set("other", "still good", 60)

    import_string(JOBS["cleanup-cache"].func)()

    assert [value for value, expires in saved().values()] == ["still good"]


def test_the_whole_site_asks_once_a_second(client, member, nominatim, clock):
    times = []
    nominatim.on_request = lambda: times.append(clock.now)

    for number in range(3):
        assert ask(client, q=f"Via Roma {number}").json()["places"]
    clock.now -= 3600  # somebody set the clock of the server
    assert ask(client, q="Via Roma 4").json()["places"]

    assert times[1] - times[0] >= 1 and times[2] - times[1] >= 1
    assert len(clock.slept) == 3 and max(clock.slept) < 1.3


def test_a_slow_service_holds_one_process_only(client, member, nominatim, clock):
    """The site has few processes: who comes second is told at once to try again."""
    other = connection.copy()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '1s'")  # an error, not a test without end
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [ADDRESS_TURN])

        assert ask(client, q=SEARCH).json() == {"places": [], "message": OUT}
        assert ask(client, lat="45.695", lng="9.686").json()["message"] == OUT
        assert (nominatim.requests, clock.slept) == ([], [])
    finally:
        other.close()  # also when that process dies

    assert ask(client, q=SEARCH).json()["places"]


@pytest.mark.parametrize("response", [None, httpx.ConnectError("no network")], ids=str)
def test_the_next_search_finds_the_way_free(client, member, nominatim, response):
    nominatim.response = response
    ask(client, q=SEARCH)

    assert not is_held(ADDRESS_TURN)


def is_held(lock):
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [lock])
            return not cursor.fetchone()[0]
    finally:
        other.close()


def test_one_connection_has_a_limit(client, member, nominatim, clock):
    for number in range(30):
        clock.now += 5
        assert ask(client, q=f"Via Roma {number}").status_code == 200

    answer = ask(client, q="Via Roma 31")

    assert answer.status_code == 429
    assert answer.json()["message"] == (
        "Too many searches in a short time. Wait ten minutes, then try again."
    )
    assert len(nominatim.requests) == 30


# ── When it does not work ────────────────────────────────────────────────

OUT = "The address search does not answer now. Try again in a minute."


@pytest.mark.parametrize(
    "response",
    [
        httpx.ConnectTimeout("slow"),
        httpx.ConnectError("no network"),
        httpx.Response(503, text="busy"),
        httpx.Response(403, text="blocked"),
        httpx.Response(302, headers={"location": "https://evil.example/"}),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"places": 1}),
        httpx.Response(200, json=[{"lat": "x", "lon": "9", "display_name": "A"}]),
        httpx.Response(200, json=[{"lat": "95", "lon": "9", "display_name": "A"}]),
        httpx.Response(200, json=["text"]),
        httpx.Response(200, content=b"[" + b" " * 300_000 + b"]"),
    ],
    ids=str,
)
def test_a_service_that_does_not_work(client, member, nominatim, response, caplog, clock):
    nominatim.response = response
    caplog.set_level(logging.DEBUG)

    answer = ask(client, q=SEARCH)

    assert answer.json() == {"places": [], "message": OUT}
    assert len(nominatim.requests) == 1
    said = " ".join([caplog.text, *(json.dumps(r.__dict__, default=str) for r in caplog.records)])
    assert "Nominatim gave no valid answer" in said
    assert "Borgo" not in said and "9.68" not in said

    # Nobody else waits for it in the next seconds
    assert ask(client, q="Milano").json()["message"] == OUT
    assert len(nominatim.requests) == 1


def test_a_service_that_never_ends_is_left(client, member, monkeypatch):
    from threading import Event

    end = Event()
    monkeypatch.setattr(addresses, "TOTAL_SECONDS", 0.05)
    monkeypatch.setattr(addresses, "_download", lambda *args: end.wait(5))

    try:
        assert ask(client, q=SEARCH).json()["message"] == OUT
    finally:
        end.set()


def test_a_search_that_works_is_not_in_the_logs(client, member, caplog):
    caplog.set_level(logging.DEBUG)

    assert ask(client, q=SEARCH).json()["places"]
    assert ask(client, lat="45.6951", lng="9.6861").json()["places"]

    said = " ".join([caplog.text, *(json.dumps(r.__dict__, default=str) for r in caplog.records)])
    assert "Borgo" not in said and "9.686" not in said


def test_the_report_of_an_error_hides_the_search(client, member, settings, monkeypatch, mailoutbox):
    """An error of the site goes to ADMINS by email, with the fields of the form."""
    settings.ADMINS = ["admin@club.example"]
    settings.DEBUG = False

    def broken(*args):
        raise RuntimeError("broken")

    monkeypatch.setattr(addresses, "find", broken)
    client.raise_request_exception = False

    assert ask(client, q=SEARCH).status_code == 500
    [report] = mailoutbox
    assert "/address-search/" in report.subject and "Borgo" not in report.body
