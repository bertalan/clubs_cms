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
