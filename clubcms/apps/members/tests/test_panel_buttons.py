"""The buttons in the panels of members and requests, pressed as in a browser."""

from datetime import date, timedelta

import pytest
from bs4 import BeautifulSoup
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.tests.browser_page import BrowserPage
from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembershipRequest
from apps.members.utils import new_expiry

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


TWICE = (
    "Nothing was added: the membership changed after you opened the page, for example "
    "with a double click. Check the expiry date below before you try again."
)


@pytest.mark.parametrize(
    "card, button",
    [
        ({"card_number": "C-1", "membership_expiry": date.today() + timedelta(days=10)}, "Renew"),
        ({"card_number": "C-1", "membership_expiry": date.today() - timedelta(days=9)}, "Renew"),
        ({"card_number": "C-1", "card_status": "terminated"}, "Issue New Card"),
        # Terminated on the day of the issue: the new expiry is the same as the old one
        (
            {
                "card_number": "C-1",
                "card_status": "terminated",
                "membership_expiry": new_expiry(365),
            },
            "Issue New Card",
        ),
        ({"card_number": None}, "Issue Card"),
    ],
)
def test_a_double_click_gives_one_period(browser, card, button):
    member = ClubUserFactory(**card)
    page = BrowserPage(browser.get(reverse("clubusers:edit", args=[member.pk])).text)
    start = card.get("membership_expiry") if button == "Renew" else None

    first = page.press(browser, button)
    [done] = [str(m) for m in browser.get(first.url).context["messages"]]
    member.refresh_from_db()
    once = (member.card_number, member.membership_expiry)
    second = page.press(browser, button)
    [said] = [str(m) for m in browser.get(second.url).context["messages"]]

    member.refresh_from_db()
    assert once[1] == new_expiry(365, start)
    assert (member.card_number, member.membership_expiry) == once
    assert done != TWICE
    assert said == TWICE


@pytest.mark.parametrize("name", ["members_renew_card", "members_issue_card"])
def test_the_page_is_compared_after_the_lock(admin_client, name):
    """With two processes the second reads the member only when the first has finished."""
    yesterday = date.today() - timedelta(days=1)
    member = ClubUserFactory(card_number="C-1", membership_expiry=yesterday)

    with CaptureQueriesContext(connection) as queries:
        admin_client.post(reverse(name, args=[member.pk]))

    reads = [q["sql"] for q in queries if f'"members_clubuser"."id" = {member.pk}' in q["sql"]]
    assert "FOR UPDATE" in reads[0]
    member.refresh_from_db()
    assert member.membership_expiry == yesterday  # no page was shown


WAITING = (
    "This member has a pending request for %s. Approve or reject it first: the "
    "approval extends the membership, and a renewal from here would be added to it."
)


@pytest.mark.parametrize(
    "card, button",
    [
        ({"card_number": "C-1", "membership_expiry": date.today() + timedelta(days=10)}, "Renew"),
        ({"card_number": "C-1", "membership_expiry": date.today() - timedelta(days=9)}, "Renew"),
        ({"card_number": "C-1", "card_status": "terminated"}, "Issue New Card"),
        ({"card_number": None}, "Issue Card"),
    ],
)
def test_a_pending_request_gives_one_period_only(browser, card, button):
    """The approval adds its own period to the one of the button."""
    member = ClubUserFactory(**card)
    address = reverse("clubusers:edit", args=[member.pk])
    page = BrowserPage(browser.get(address).text)
    asked = MembershipRequest.objects.create(
        user=member, product=ProductFactory(name="Gold & more")
    )

    # The page was open before the request
    response = page.press(browser, button)

    before = member.membership_expiry
    member.refresh_from_db()
    assert member.membership_expiry == before
    opened = browser.get(response.url)
    assert [str(m) for m in opened.context["messages"]] == [WAITING % "Gold & more"]

    # From now on it has the way to the request in place of the button
    soup = BeautifulSoup(opened.content, "html.parser")
    assert not soup.select("button[form='card-renew'], button[form='card-issue']")
    request_page = reverse("membership_requests:edit", args=[asked.pk])
    assert soup.select_one(f".card-actions-panel a[href='{request_page}']")
    assert WAITING % "Gold & more" in soup.select_one(".card-actions-panel").get_text()

    assert "Card" in press(browser, request_page, "Approve & Issue Card")
    member.refresh_from_db()
    assert member.membership_expiry == new_expiry(
        asked.product.validity_days, before if card.get("card_status") is None else None
    )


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
