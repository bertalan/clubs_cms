"""What a partner club sends us never runs as a script on our site."""

import io
import json
import urllib.request
from datetime import timedelta

import pytest
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ExternalEventFactory, FederatedClubFactory
from apps.federation.models import ExternalEvent, FederationInfoPage
from apps.federation.sync.tasks import sync_club_events

pytestmark = pytest.mark.django_db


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
    sync(club, [{**event, "event_name": "New name"}])
    saved.refresh_from_db()
    assert saved.event_name == "New name"
    assert (saved.is_approved, saved.is_hidden) == (not auto_import, True)
