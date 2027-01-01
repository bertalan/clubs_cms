"""How many people of the other clubs are interested: a number from 3 up, and never a name."""

import json
from datetime import date, timedelta
from io import BytesIO
from itertools import count
from urllib.error import HTTPError, URLError

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.utils import timezone

from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    ExternalEventFactory,
    FederatedClubFactory,
)
from apps.federation import interest
from apps.federation.api.views import FEDERATION_RATE_LIMIT
from apps.federation.models import ExternalEventInterest
from apps.federation.sync import tasks
from apps.federation.sync.tasks import sync_interest_counts
from apps.federation.tests.test_api import INTEREST_URL, signed_headers

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

URL = "/admin/reports/partner-interest/"


@pytest.fixture
def partner():
    return FederatedClubFactory(name="Mandello", outbound_key="k", outbound_secret="s")


@pytest.fixture
def event():
    return EventPageFactory(title="Raduno", start_date=timezone.now() + timedelta(days=9))


@pytest.fixture
def receive(client, partner):
    """What a partner sends to us."""

    def send(event_id, counts):
        body = json.dumps({"event_id": event_id, "counts": counts}).encode()
        headers = signed_headers(
            partner.inbound_key, partner.inbound_secret, "POST", INTEREST_URL, body
        )
        return client.post(
            INTEREST_URL, body, content_type="application/json", follow=True, **headers
        )

    return send


@pytest.fixture
def staff(client):
    def sign_in(*codenames):
        user = ClubUserFactory()
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        client.force_login(user)
        return client

    return sign_in


def rows_of(response):
    assert response.status_code == 200
    table = BeautifulSoup(response.content, "html.parser").select("table.listing tbody tr")
    return [[cell.get_text(strip=True) for cell in row("td")] for row in table]


# ---------------------------------------------------------------------------
# What we send
# ---------------------------------------------------------------------------


@pytest.fixture
def theirs(partner):
    return ExternalEventFactory(source_club=partner, external_id="77")


def choose(event, **levels):
    """So many other members choose each level."""
    for level, people in levels.items():
        for user in ClubUserFactory.create_batch(people):
            ExternalEventInterest.objects.create(
                user=user, external_event=event, interest_level=level
            )


@pytest.fixture
def sent(monkeypatch):
    """The messages to the partners, by event. ``answers`` has the errors to give, in order."""

    class Sent(list):
        answers = []

        def flush(self):
            messages, self[:] = list(self), []
            return messages

    messages = Sent()

    def urlopen(request, timeout):
        if messages.answers and (error := messages.answers.pop(0)):
            raise error
        body = json.loads(request.data)
        messages.append((body["event_id"], body["counts"]))
        return BytesIO(b'{"status": "ok"}')

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return messages


@pytest.fixture
def night(monkeypatch):
    """The next night comes: the numbers of the day, then the first messages."""
    days = count(1)

    def come():
        today = date(2027, 5, next(days))
        monkeypatch.setattr(interest.timezone, "localdate", lambda: today)
        interest.count_interests()
        sync_interest_counts()

    return come


def refused(code):
    return HTTPError("https://partner.example", code, "", {}, None)


def test_a_number_below_three_does_not_leave(theirs, sent, night):
    choose(theirs, going=3, interested=2, maybe=1)

    night()

    assert sent == [("77", {"going": 3})]


def test_the_first_people_send_no_message(theirs, sent, night):
    choose(theirs, going=2, interested=2, maybe=2)

    night()

    assert sent == []


def test_a_choice_changes_nothing_until_the_next_night(theirs, sent, night):
    choose(theirs, going=3, interested=3)
    night()
    assert sent.flush() == [("77", {"going": 3, "interested": 3})]

    choose(theirs, going=1)
    sync_interest_counts()
    interest.count_interests()  # the job runs again, for example after a stop of the worker
    sync_interest_counts()
    assert sent == []

    night()
    assert sent == [("77", {"going": 4, "interested": 3})]


def test_an_empty_message_only_replaces_numbers(theirs, sent, night):
    choose(theirs, going=3)
    night()
    sent.flush()

    theirs.interests.first().delete()
    night()
    assert sent.flush() == [("77", {})]

    theirs.interests.all().delete()
    night()
    assert sent == []


def test_numbers_that_never_arrived_need_no_empty_message(theirs, sent, night):
    choose(theirs, going=3)
    sent.answers = [URLError("no answer")]
    night()

    theirs.interests.first().delete()
    night()

    assert sent == []


def test_what_did_not_arrive_goes_the_next_hour_as_it_was(theirs, sent, night):
    choose(theirs, going=3)
    sent.answers = [refused(429)]
    night()
    choose(theirs, going=1)

    sync_interest_counts()
    sync_interest_counts()

    assert sent == [("77", {"going": 3})]


def test_a_partner_that_accepts_no_more_gets_no_other_request(partner, sent, night):
    for name in "ab":
        choose(ExternalEventFactory(source_club=partner, external_id=name), going=3)
    sent.answers = [refused(429)]

    night()
    assert sent == []

    sync_interest_counts()
    assert {event for event, _counts in sent} == set("ab")


def test_an_event_that_the_partner_took_away_does_not_stop_the_others(partner, sent, night):
    for day in (1, 2):
        event = ExternalEventFactory(
            source_club=partner,
            external_id=str(day),
            start_date=timezone.now() + timedelta(days=day),
        )
        choose(event, maybe=3)
    sent.answers = [refused(404)]

    night()
    sync_interest_counts()

    assert sent == [("2", {"maybe": 3})]


def test_many_events_take_more_than_one_hour(partner, sent, night, monkeypatch):
    monkeypatch.setattr(tasks, "INTERESTS_PER_HOUR", 2)
    for name in "abcde":
        choose(ExternalEventFactory(source_club=partner, external_id=name), going=3)

    night()
    numbers = [len(sent)]
    for _ in range(3):
        sync_interest_counts()
        numbers.append(len(sent))

    assert numbers == [2, 4, 5, 5]
    assert {event for event, _counts in sent} == set("abcde")


def test_the_requests_of_an_hour_stay_below_the_limit():
    # The others are the events, the areas of roadside help and the button of the staff
    assert tasks.INTERESTS_PER_HOUR <= FEDERATION_RATE_LIMIT - 10


def test_an_event_that_has_started_sends_nothing(theirs, sent, night):
    choose(theirs, going=3)
    type(theirs).objects.update(start_date=timezone.now() - timedelta(minutes=1))

    night()

    assert sent == []


@pytest.mark.parametrize("state", [{"is_active": False}, {"is_approved": False}])
def test_a_club_out_of_the_network_gets_nothing(partner, theirs, sent, night, state):
    choose(theirs, going=3)
    type(partner).objects.update(**state)

    night()

    assert sent == []


# ---------------------------------------------------------------------------
# What we receive
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("codename", ["change_eventregistration", "change_federatedclub"])
def test_staff_read_the_numbers(receive, staff, partner, event, codename):
    assert receive(event.pk, {"going": 5, "interested": 3, "maybe": 2}).status_code == 200

    [row] = rows_of(staff(codename).get(URL))

    assert row[0] == "Raduno"
    assert row[2:] == ["Mandello", "5", "3", "fewer than 3"]


def test_the_last_numbers_replace_the_earlier_ones(receive, staff, event):
    receive(event.pk, {"going": 5})
    receive(event.pk, {"interested": 4})
    client = staff("change_eventregistration")

    assert rows_of(client.get(URL))[0][3:] == ["fewer than 3", "4", "fewer than 3"]

    receive(event.pk, {})
    assert rows_of(client.get(URL)) == []


def test_only_coming_events_and_clubs_in_the_network(receive, staff, partner, event):
    receive(event.pk, {"going": 5})
    client = staff("change_eventregistration")
    assert len(rows_of(client.get(URL))) == 1

    type(partner).objects.update(is_active=False)
    assert rows_of(client.get(URL)) == []

    type(partner).objects.update(is_active=True)
    type(event).objects.update(start_date=timezone.now() - timedelta(days=1))
    assert rows_of(client.get(URL)) == []


@pytest.mark.parametrize(
    "counts",
    [None, "many", [5], {"going": "<b>5</b>"}, {"going": True}, {"going": -5}, {"names": ["Ada"]}],
)
def test_only_numbers_are_kept(receive, event, counts):
    assert receive(event.pk, counts).status_code == 200

    assert interest.numbers_received() == []


@pytest.mark.parametrize("event_id", ["abc", {"a": 1}, [1], 999999])
def test_an_event_that_is_not_ours(receive, event_id):
    assert receive(event_id, {"going": 5}).status_code == 404


def test_a_body_that_is_not_an_object(client, partner):
    body = b"[1, 2]"
    headers = signed_headers(partner.inbound_key, partner.inbound_secret, "POST", INTEREST_URL, body)

    response = client.post(INTEREST_URL, body, content_type="application/json", **headers)

    assert response.status_code == 400


def test_who_does_not_manage_events_or_clubs_does_not_read_them(staff, switch):
    client = staff("view_clubuser")
    assert client.get(URL).status_code == 302
    assert URL not in client.get("/admin/").content.decode()

    client = staff("change_eventregistration")
    assert URL in client.get("/admin/").content.decode()
    switch(federation_enabled=False)
    assert client.get(URL, follow=True).status_code == 404
    assert URL not in client.get("/admin/").content.decode()
