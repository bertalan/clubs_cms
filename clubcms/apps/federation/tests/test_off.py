"""A club that exchanges nothing: nothing leaves the site and nothing enters."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse
from wagtail.models import Page

from apps.factories import ClubUserFactory, ExternalEventFactory
from apps.federation.models import FederatedClub, FederationInfoPage
from apps.federation.sync import tasks
from apps.members.forms import NotificationPreferencesForm

pytestmark = pytest.mark.django_db

PARTNER_FIELDS = {"partner_updates", "partner_events", "partner_event_comments"}


@pytest.fixture
def no_calls(monkeypatch):
    """The test fails if the site calls another one."""

    def refuse(*args, **kwargs):
        raise AssertionError("the site called a partner")

    monkeypatch.setattr("urllib.request.urlopen", refuse)


def test_the_addresses_for_the_partners_are_closed(client, switch):
    events, interest = reverse("federation_api:events"), reverse("federation_api:interest")

    # Django first tries the address with a language, as for any other that does not exist.
    assert client.get(events, follow=True).status_code == 404
    response = client.post(interest, {}, content_type="application/json", follow=True)
    assert response.status_code == 404

    switch(federation_enabled=True)

    assert client.get(events).status_code == 401
    assert client.post(interest, {}, content_type="application/json").status_code == 401


def test_every_page_about_the_partners_is_closed(client):
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=FederationInfoPage(title="Partners", slug="partners-off"))
    event = ExternalEventFactory()
    client.force_login(ClubUserFactory())
    path = page.reverse_subpage("event_detail", args=[event.source_club.short_code, event.pk])

    for address in ("", "events/", path):
        assert client.get(page.url + address).status_code == 404, address
    for action in ("interest/", "comment/"):
        data = {"interest_level": "going", "content": "Hello"}
        assert client.post(page.url + path + action, data).status_code == 404, action
    assert not event.interests.exists()
    assert not event.comments.exists()


def test_the_jobs_and_the_command_call_nobody(no_calls, run_jobs):
    event = ExternalEventFactory()

    tasks.sync_all_clubs()
    tasks.sync_interest_counts()
    assert run_jobs() == 0
    assert tasks.sync_partner(str(event.source_club.pk)) is False
    for options in ([], [f"--club={event.source_club.short_code}"], ["--interests"]):
        with pytest.raises(CommandError, match="switched off"):
            call_command("sync_federation", *options, stdout=StringIO())


def test_the_old_events_can_still_be_deleted():
    out = StringIO()
    call_command("sync_federation", "--cleanup", stdout=out)

    assert "DRY RUN" in out.getvalue()


def test_the_panel_does_not_call_and_does_not_offer_it(
    admin_client, admin_menu_urls, no_calls, switch
):
    club = ExternalEventFactory().source_club
    club.outbound_key, club.outbound_secret = "pk_x", "sk_x"
    club.save()
    index = reverse(FederatedClub.snippet_viewset.get_url_name("list"))

    response = admin_client.post(reverse("federation_test_connection", args=[club.pk]), follow=True)

    assert "switched off" in response.content.decode()
    assert index not in admin_menu_urls()

    switch(federation_enabled=True)

    assert index in admin_menu_urls()


def test_the_notification_settings_do_not_ask(switch):
    member = ClubUserFactory()
    assert not PARTNER_FIELDS & set(NotificationPreferencesForm(instance=member).fields)

    switch(federation_enabled=True)

    assert PARTNER_FIELDS <= set(NotificationPreferencesForm(instance=member).fields)
