"""A partner event that staff did not approve, or hid, is closed on every route."""

import pytest
from wagtail.models import Page

from apps.factories import ExternalEventFactory
from apps.federation.models import (
    ExternalEventComment,
    ExternalEventInterest,
    FederationInfoPage,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture
def act(client, active_member):
    """Send one request to a route of an event as an active member."""
    home = Page.objects.get(depth=2)
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-h"))
    client.force_login(active_member)

    def send(name, event, **data):
        url = page.url + page.reverse_subpage(
            name, args=[event.source_club.short_code, event.pk]
        )
        return client.post(url, data) if data else client.get(url)

    return send


@pytest.mark.parametrize("state", [{"is_hidden": True}, {"is_approved": False}])
def test_no_route_accepts_an_event_that_is_not_shown(act, active_member, state):
    event = ExternalEventFactory(**state)
    comment = ExternalEventComment.objects.create(
        user=active_member, external_event=event, content="Before"
    )

    assert act("event_detail", event).status_code == 404
    assert act("set_interest", event, interest_level="going").status_code == 404
    assert act("add_comment", event, content="After").status_code == 404
    assert act("delete_comment", event, comment_id=comment.pk).status_code == 404

    assert not ExternalEventInterest.objects.exists()
    assert list(ExternalEventComment.objects.values_list("content", "is_deleted")) == [
        ("Before", False)
    ]


def test_an_answer_that_does_not_exist_gets_a_page_that_says_so(act):
    response = act("set_interest", ExternalEventFactory(), interest_level="never")

    assert response.status_code == 400
    assert response.templates[0].name == "error.html"
    assert "Choose one of the answers of the page." in response.content.decode()
    assert not ExternalEventInterest.objects.exists()


def test_the_address_of_an_answer_leads_back_to_the_event(act, client):
    """Who logs in again after an answer comes back here with a GET."""
    event = ExternalEventFactory()

    response = act("set_interest", event)

    assert client.get(response.url).context["event"] == event


def test_every_route_accepts_an_event_that_is_shown(act):
    event = ExternalEventFactory()
    assert act("event_detail", event).status_code == 200
    assert act("set_interest", event, interest_level="going").status_code == 302
    assert act("add_comment", event, content="See you there").status_code == 302
    comment = ExternalEventComment.objects.get()
    assert act("delete_comment", event, comment_id=comment.pk).status_code == 302

    assert ExternalEventInterest.objects.get().interest_level == "going"
    comment.refresh_from_db()
    assert comment.is_deleted


def test_the_addresses_in_the_text_of_a_partner_are_not_in_clear(act):
    event = ExternalEventFactory(
        event_name="Rally, rally@partner.example",
        description='<p>Ask <a href="mailto:ada@partner.example">Ada</a> or bo@partner.example</p>',
        is_approved=True,
    )

    html = act("event_detail", event).content.decode()

    assert "Rally, rally [at] partner [dot] example" in html
    assert "@partner.example" not in html
    assert html.count("data-email=") >= 2
