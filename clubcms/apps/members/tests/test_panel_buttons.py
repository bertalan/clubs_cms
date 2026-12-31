"""The buttons in the panels of members and requests, pressed as in a browser."""

from datetime import date, timedelta

import pytest
from django.test import Client
from django.urls import reverse

from apps.core.tests.browser_page import BrowserPage
from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembershipRequest

pytestmark = pytest.mark.django_db


@pytest.fixture()
def browser():
    """A browser of staff: the site checks the CSRF token, as online."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


def press(browser, address, text, **typed):
    page = BrowserPage(browser.get(address).text)
    response = page.press(browser, text, **typed)
    assert response.status_code == 302, response.status_code
    return " ".join(str(m) for m in browser.get(response.url).context["messages"])


@pytest.fixture()
def pending():
    return MembershipRequest.objects.create(user=ClubUserFactory(), product=ProductFactory())


def test_approve_issues_the_card(browser, pending):
    address = reverse("membership_requests:edit", args=[pending.pk])

    said = press(browser, address, "Approve & Issue Card")

    pending.refresh_from_db()
    assert pending.status == "approved"
    assert pending.user.card_number and pending.user.card_number in said


def test_reject_keeps_the_reason(browser, pending):
    address = reverse("membership_requests:edit", args=[pending.pk])

    said = press(browser, address, "Reject", reason="Duplicate request")

    pending.refresh_from_db()
    assert pending.status == "rejected"
    assert "Duplicate request" in pending.admin_notes
    assert "Request rejected." in said


def test_enter_in_the_reason_rejects(browser, pending):
    page = BrowserPage(
        browser.get(reverse("membership_requests:edit", args=[pending.pk])).text
    )
    [reason] = [control for control in page.controls if control.get("name") == "reason"]

    assert [button["text"] for button in page.submits(reason["owner"])] == ["Reject"]


@pytest.mark.parametrize(
    "before, button, typed, after",
    [
        ("active", "Renew", {}, "active"),
        ("active", "Suspend Card", {"reason": "Unpaid dues"}, "suspended"),
        ("active", "Terminate Card", {"reason": "Resigned"}, "terminated"),
        ("suspended", "Reactivate", {}, "active"),
        ("suspended", "Terminate Card", {"reason": ""}, "terminated"),
        ("terminated", "Issue New Card", {}, "active"),
    ],
)
def test_the_card_buttons(browser, before, button, typed, after):
    expiry = date.today() + timedelta(days=10)
    member = ClubUserFactory(card_number="C-1", card_status=before, membership_expiry=expiry)

    press(browser, reverse("clubusers:edit", args=[member.pk]), button, **typed)

    member.refresh_from_db()
    assert member.card_status == after
    assert member.card_status_reason == typed.get("reason", "")
    assert (member.membership_expiry > expiry) == (button in ("Renew", "Issue New Card"))
    assert (member.card_number != "C-1") == (button == "Issue New Card")


def test_the_first_card(browser):
    member = ClubUserFactory(card_number=None)

    press(browser, reverse("clubusers:edit", args=[member.pk]), "Issue Card")

    member.refresh_from_db()
    assert member.card_number


def test_a_card_that_somebody_terminated_meanwhile_is_not_renewed(browser):
    """The page was still open with the button, so the answer must say what to do."""
    expiry = date.today() + timedelta(days=10)
    member = ClubUserFactory(card_number="C-1", membership_expiry=expiry)
    page = BrowserPage(browser.get(reverse("clubusers:edit", args=[member.pk])).text)
    type(member).objects.update(card_status="terminated")

    response = page.press(browser, "Renew")

    said = [str(message) for message in browser.get(response.url).context["messages"]]
    member.refresh_from_db()
    assert (member.card_status, member.membership_expiry) == ("terminated", expiry)
    assert said == [
        "This card is permanently terminated. To restore membership, issue a new card."
    ]
