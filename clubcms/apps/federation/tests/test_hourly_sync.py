"""Every hour each partner has a job of its own: one that is silent leaves the others out of it."""

import json
from io import BytesIO, StringIO
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

import pytest
from django.core.management import call_command
from django_q.models import OrmQ
from wagtail.models import Page

from apps.factories import FederatedClubFactory
from apps.federation.models import ExternalEvent
from apps.federation.sync.tasks import sync_all_clubs
from apps.mutual_aid.models import MutualAidPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

EVENT = {"id": "77", "event_name": "Lake ride", "start_date": "2027-06-05T09:00:00+00:00"}
AREAS = {"areas": [{"area": "Pisa", "members": 3}]}


@pytest.fixture(autouse=True)
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="aid", enable_federation=True)
    )


@pytest.fixture
def partners():
    return [
        FederatedClubFactory(
            name=name, base_url=f"https://{name}.example", outbound_key="pk", outbound_secret="sk",
            aid_areas=[{"area": "Lecco", "members": 4}],
        )
        for name in ("alfa", "beta", "gamma")
    ]  # fmt: skip


@pytest.fixture
def network(monkeypatch):
    """The sites of the partners: ``errors`` by host. Keeps the requests."""

    class Network(list):
        errors = {}

        def asked(self, host):
            return [path for name, path in self if name == host]

    sites = Network()

    def urlopen(request, timeout):
        address = urlsplit(request.full_url)
        sites.append((address.netloc, address.path))
        if error := sites.errors.get(address.netloc):
            raise error
        is_about_aid = address.path.endswith("/aid-areas/")
        return BytesIO(json.dumps(AREAS if is_about_aid else {"events": [EVENT]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return sites


@pytest.mark.parametrize("error", [URLError("timed out"), TimeoutError("timed out")])
def test_a_silent_partner_does_not_leave_out_the_others(partners, network, run_jobs, error):
    silent, *others = partners
    network.errors["alfa.example"] = error

    sync_all_clubs()
    assert network == [], "the periodic job only queues"
    assert run_jobs() == 3

    assert {event.source_club for event in ExternalEvent.objects.all()} == set(others)
    for club in partners:
        club.refresh_from_db()
    assert [club.aid_areas for club in others] == [AREAS["areas"]] * 2
    assert silent.aid_areas == [], "nobody knows if they are still true"
    assert len(network.asked("alfa.example")) == 1, "a second wait could fill the job"


def test_a_partner_with_an_error_is_still_asked_for_the_areas(partners, network, run_jobs):
    network.errors["alfa.example"] = HTTPError("https://alfa.example", 500, "", {}, None)

    sync_all_clubs()
    run_jobs()

    assert len(network.asked("alfa.example")) == 2


def test_a_partner_that_still_waits_is_not_queued_again(partners, network, run_jobs):
    sync_all_clubs()
    sync_all_clubs()
    assert OrmQ.objects.count() == 3

    OrmQ.objects.order_by("pk").first().delete()
    sync_all_clubs()
    assert OrmQ.objects.count() == 3

    assert run_jobs() == 3
    sync_all_clubs()
    assert OrmQ.objects.count() == 3, "the next hour asks again"


def test_the_queue_can_hold_anything_else(partners):
    OrmQ.objects.create(key="clubcms", payload="from another key")

    sync_all_clubs()

    assert OrmQ.objects.count() == 4


def test_a_job_that_fails_leaves_the_queue(partners):
    """The worker would repeat it every two minutes, for ever."""
    sync_all_clubs()

    assert [job.task["ack_failure"] for job in OrmQ.objects.all()] == [True] * 3


def test_a_partner_switched_off_in_the_meantime_is_not_asked(partners, network, run_jobs, switch):
    sync_all_clubs()
    partners[0].is_active = False
    partners[0].save()
    run_jobs()
    assert network.asked("alfa.example") == [] and network.asked("beta.example")

    network.clear()
    sync_all_clubs()
    switch(federation_enabled=False)
    run_jobs()
    assert network == []


def test_the_command_asks_everybody_at_once(partners, network):
    network.errors["alfa.example"] = URLError("timed out")
    out = StringIO()

    call_command("sync_federation", stdout=out)

    assert "2 succeeded, 1 failed" in out.getvalue()
    assert ExternalEvent.objects.count() == 2
    assert not OrmQ.objects.exists()
