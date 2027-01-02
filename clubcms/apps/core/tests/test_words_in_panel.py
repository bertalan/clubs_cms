"""The panel speaks to people: no None, True or False, and no state in the words of the database."""

import pytest
from bs4 import BeautifulSoup
from django.db import models
from django.urls import reverse
from django.utils import timezone, translation
from wagtail import hooks
from wagtail.snippets.models import get_snippet_models

from apps.factories import (
    ClubUserFactory,
    ContactMessageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
    PhotoUploadFactory,
    ProductFactory,
)
from apps.core.models import Comment, Reaction
from apps.federation.models import ExternalEventComment, ExternalEventInterest
from apps.members.models import MembershipRequest
from apps.mutual_aid.models import AidPrivacySettings
from apps.notifications.models import NotificationQueue, PushSubscription
from apps.website.models import NewsletterCategory

pytestmark = pytest.mark.django_db

NOT_WORDS = {"None", "True", "False"}


def membership_request():
    return MembershipRequest.objects.create(user=ClubUserFactory(), product=ProductFactory())


def push_subscription():
    return PushSubscription.objects.create(user=ClubUserFactory(), endpoint="https://push.example/1")


def notice():
    return NotificationQueue.objects.create(
        recipient=ClubUserFactory(),
        notification_type="event_published",
        title="New ride",
        body="On Sunday",
        channel="email",
        scheduled_for=timezone.now(),
    )


def category():
    return NewsletterCategory.objects.create(name="Rides", slug="rides")


SNIPPETS = "wagtailsnippets_federation_"
PAGES = {
    "clubusers": ClubUserFactory,
    "membership_requests": membership_request,
    "eventregistrations": EventRegistrationFactory,
    "contactmessage": ContactMessageFactory,
    "newslettercategory": category,
    "newslettersubscription": NewsletterSubscriptionFactory,
    "sentnewsletter": NewsletterFactory,
    "notificationqueue": notice,
    "pushsubscription": push_subscription,
    f"{SNIPPETS}federatedclub": FederatedClubFactory,
    f"{SNIPPETS}externalevent": ExternalEventFactory,
}
WITH_DETAILS = [
    name for name in PAGES if name != "newslettercategory" and not name.startswith(SNIPPETS)
]


def texts(client, address):
    answer = client.get(address)
    assert answer.status_code == 200
    page = BeautifulSoup(answer.content, "html.parser").main
    # The last one is an empty counter of Wagtail, never shown.
    for unseen in page.select("script, template, [data-side-panel-toggle-counter]"):
        unseen.decompose()
    return list(page.stripped_strings)


def not_words(shown):
    """Each of them with the text before it, which says where it is."""
    return [pair for pair in zip(shown, shown[1:], strict=False) if pair[1] in NOT_WORDS]


@pytest.fixture(autouse=True)
def everything_on(all_functions_on):
    """Otherwise the pages of a function that is off are not there."""


# ---------------------------------------------------------------------------
# Lists, details and forms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", PAGES)
def test_a_list_has_words(admin_client, name):
    PAGES[name]()

    page = "list" if name.startswith(SNIPPETS) else "index"

    assert not_words(texts(admin_client, reverse(f"{name}:{page}"))) == []


@pytest.mark.parametrize("name", WITH_DETAILS)
def test_the_details_have_words(admin_client, name):
    row = PAGES[name]()

    shown = texts(admin_client, reverse(f"{name}:inspect", args=[row.pk]))

    assert not_words(shown) == []
    assert "-" in shown or name == "contactmessage"  # what is not there


@pytest.mark.parametrize("name", [name for name in PAGES if name not in ("contactmessage", "pushsubscription")])
def test_a_field_without_a_value_is_empty_in_the_form(admin_client, name):
    row = PAGES[name]()

    shown = texts(admin_client, reverse(f"{name}:edit", args=[row.pk]))

    assert not_words(shown) == []


def test_a_yes_and_a_no(admin_client):
    ClubUserFactory(is_active=False, first_name="Ada", last_name="Gone")

    shown = texts(admin_client, reverse("clubusers:index"))

    assert "No" in shown and "Yes" in shown  # "Yes" is who is looking


def own_columns(viewset):
    columns = getattr(viewset, "list_display", None)
    return columns if isinstance(columns, (list, tuple)) else []


def test_no_list_has_a_bare_yes_or_no():
    """A new list cannot forget it: a field by its name shows True and False."""
    viewsets = [snippet.snippet_viewset for snippet in get_snippet_models()]
    for hook in hooks.get_hooks("register_admin_viewset"):
        found = hook()
        for one in found if isinstance(found, (list, tuple)) else [found]:
            viewsets += getattr(one, "registerables", None) or [one]
    bare = [
        f"{viewset.model.__name__}.{column}"
        for viewset in viewsets
        if hasattr(viewset, "model") and hasattr(viewset.model, "_meta")
        for column in own_columns(viewset)
        if isinstance(column, str)
        and column in {field.name for field in viewset.model._meta.fields}
        and isinstance(viewset.model._meta.get_field(column), models.BooleanField)
    ]

    assert len(viewsets) > 20
    assert bare == []


# ---------------------------------------------------------------------------
# The name of a row: title of its page, question before it is deleted
# ---------------------------------------------------------------------------


def test_the_name_of_a_registration_has_its_state_in_words():
    registration = EventRegistrationFactory(status="waitlist")

    assert str(registration).endswith("(Waitlist)")
    with translation.override("it"):
        assert str(registration).endswith(f"({registration.get_status_display()})")
        assert not str(registration).endswith("(Waitlist)")


@pytest.mark.parametrize(
    "make, english",
    [
        (lambda: NewsletterSubscriptionFactory(is_active=True), "active"),
        (lambda: AidPrivacySettings.objects.create(user=ClubUserFactory()), "Aid privacy for"),
        (push_subscription, "Push sub"),
        (PhotoUploadFactory, "Photo #"),
    ],
)
def test_the_name_of_a_row_follows_the_language(make, english):
    row = make()

    with translation.override("it"):
        assert english not in str(row).replace(getattr(row, "email", "") or "", "")


def test_the_names_of_reactions_and_comments_follow_the_language(add_translations):
    add_translations("it", {
        "Like": "Mi piace",
        "Approved": "Approvato",
        "Going": "Partecipo",
        "{reaction} by {user} on {title}": "{reaction} di {user} su {title}",
        "Comment by {user} ({status})": "Commento di {user} ({status})",
        "Comment by {user} on {event}": "Commento di {user} su {event}",
    })
    user, page = ClubUserFactory(display_name="Ada R."), EventPageFactory(title="Winter ride")
    event = ExternalEventFactory(event_name="Rally", source_club__short_code="PISA")
    rows = [
        Reaction(user=user, content_object=page),
        Comment(user=user, moderation_status="approved"),
        ExternalEventComment(user=user, external_event=event),
        ExternalEventInterest(user=user, external_event=event, interest_level="going"),
    ]

    with translation.override("it"):
        assert [str(row) for row in rows] == [
            "Mi piace di Ada R. su Winter ride",
            "Commento di Ada R. (Approvato)",
            "Commento di Ada R. su Rally (PISA)",
            "Ada R. - Partecipo - Rally (PISA)",
        ]
