"""How many people of the other clubs are interested: a number from 3 up, and never a name."""

import json
from datetime import timedelta
from unittest.mock import patch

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
from apps.federation.models import ExternalEventInterest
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


def test_a_number_below_three_does_not_leave(partner):
    event = ExternalEventFactory(source_club=partner, external_id="77")
    for level, people in {"going": 3, "interested": 2, "maybe": 1}.items():
        for user in ClubUserFactory.create_batch(people):
            ExternalEventInterest.objects.create(
                user=user, external_event=event, interest_level=level
            )

    with patch("urllib.request.urlopen") as urlopen:
        sync_interest_counts()

    (request,) = urlopen.call_args.args
    assert json.loads(request.data)["counts"] == {"going": 3}


def test_an_event_that_has_started_sends_nothing(partner):
    event = ExternalEventFactory(
        source_club=partner, start_date=timezone.now() - timedelta(minutes=1)
    )
    for user in ClubUserFactory.create_batch(3):
        ExternalEventInterest.objects.create(
            user=user, external_event=event, interest_level="going"
        )

    with patch("urllib.request.urlopen") as urlopen:
        sync_interest_counts()

    urlopen.assert_not_called()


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
