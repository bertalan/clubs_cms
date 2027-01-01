"""Whoever deletes an account in the admin, from any page, deletes what a request deletes."""

import pytest
from allauth.account.models import EmailAddress
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from wagtail.log_actions import log
from wagtail.models import ModelLogEntry

from apps.core.models import Comment
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import decide, record_payment
from apps.factories import AidRequestFactory, ClubUserFactory, EventRegistrationFactory
from apps.members import deletion
from apps.members.models import ClubUser
from apps.members.tests import test_deletion_request as on_request
from apps.members.tests.test_deletion_request import (
    count_rows,
    event_in,
    is_there,
    rows_with_the_address,
)
from apps.mutual_aid.models import AidRequest
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db

# The same people and the same browser of the staff.
english, ada, boss, panel = on_request.english, on_request.ada, on_request.boss, on_request.panel

WAYS = ["members", "users", "bulk"]


def page_of(way, *members):
    if way == "bulk":
        page = reverse("wagtail_bulk_action", args=["members", "clubuser", "delete"])
        page += "?" + "&".join(f"id={member.pk}" for member in members)
        return page + "&next=" + reverse("wagtailusers_users:index")
    [member] = members
    pages = {"members": "clubusers:delete", "users": "wagtailusers_users:delete"}
    return reverse(pages[way], args=[member.pk])


def delete(browser, way, *members):
    return browser.post(page_of(way, *members), follow=True)


@pytest.mark.parametrize("way", WAYS)
def test_every_page_deletes_what_a_request_deletes(ada, boss, panel, way, mailoutbox):
    rows_with_the_address("ADA@example.org")
    rows_with_the_address("other@example.org")
    sent = AidRequestFactory(requester_user=ada)
    paid = EventRegistrationFactory(
        event=event_in(-20), user=ada, payment_amount=20, payment_status="paid", notes="No garlic"
    )
    driver = EventRegistrationFactory(
        event=event_in(5),
        user=ClubUserFactory(),
        has_passenger=True,
        passenger_member=ada,
        passenger_first_name="Ada",
    )
    comment = Comment.objects.create(user=ada, content="Hello", content_object=paid.event)
    for row in (ada, comment):
        log(instance=row, action="wagtail.edit", user=boss)

    answer = delete(panel, way, ada)

    assert "1 account was deleted: Ada" in answer.text
    assert not is_there(ada)
    paid.refresh_from_db()
    driver.refresh_from_db()
    assert (paid.user, paid.notes, paid.payment_amount) == (None, "", 20)
    assert (driver.passenger_member, driver.passenger_first_name) == (None, "")
    assert not AidRequest.objects.filter(pk=sent.pk).exists()
    # Of each kind the row of the other address, and the two registrations above.
    assert count_rows() == [1, 1, 1, 3]
    assert not ModelLogEntry.objects.filter(label__contains="Ada").exists()
    assert mailoutbox == []


@pytest.mark.parametrize("way", WAYS)
def test_every_page_gives_the_place_to_the_waiting_list(ada, panel, way):
    event = event_in(5, max_attendees=1)
    EventRegistrationFactory(
        event=event, user=ada, status="registered", payment_amount=20, payment_status="pending"
    )
    waiting = EventRegistrationFactory(event=event, user=ClubUserFactory(), status="waitlist")

    delete(panel, way, ada)

    waiting.refresh_from_db()
    assert waiting.holds_seats
    assert EventRegistration.objects.get(user=None).status == "cancelled"


@pytest.mark.parametrize("way", WAYS)
def test_money_for_an_event_to_come_stops_every_page(ada, panel, way):
    EventRegistrationFactory(
        event=event_in(5), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )

    answer = delete(panel, way, ada)

    assert "First decide about the refund" in answer.text
    assert "deleted." not in answer.text
    assert is_there(ada)


@pytest.mark.parametrize("way", [*WAYS, "request"])
def test_money_of_a_payment_set_to_pending_is_to_decide(ada, boss, panel, way):
    """Staff had set it to pending, so nothing stops the deletion, but the club has the money."""
    mine = EventRegistrationFactory(
        event=event_in(5, title="Alps"), user=ada, status="confirmed", payment_amount=50
    )
    record_payment("paypal", "order-1", "CAP-1", registration_pk=mine.pk, amount=50)
    EventRegistration.objects.filter(pk=mine.pk).update(payment_status="pending")

    if way == "request":
        deletion.ask(ada)
        panel.post(reverse("members_deletion", args=[ada.pk]))
    else:
        answer = delete(panel, way, ada).text
        assert "A payment still waits for your decision" in answer

    assert not is_there(ada)
    late = LatePayment.objects.waiting().get()
    assert (late.payment_id, late.amount, late.event_title) == ("CAP-1", 50, "Alps")
    notices = NotificationQueue.objects.filter(recipient=boss, title="Payment to check: Alps")
    assert "50.00 €" in notices.get().body
    assert decide(late.pk, "refunded")
    assert sum(row.amount for row in MoneyMovement.objects.all()) == 0


def named(name):
    return ClubUserFactory(first_name="", last_name="", display_name=name)


def test_one_who_cannot_go_does_not_keep_the_others(ada, boss, panel):
    EventRegistrationFactory(
        event=event_in(5), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )
    others = [named(name) for name in ("Bea", "Carlo")]

    answer = delete(panel, "bulk", ada, *others)

    assert "2 accounts were deleted: Bea, Carlo." in answer.text
    assert f"{ada.get_visible_name(viewer=boss)}: The member has paid" in answer.text
    assert [is_there(member) for member in (ada, *others)] == [True, False, False]


def test_an_error_does_not_hide_what_happened_to_the_others(panel, monkeypatch, caplog):
    members = [named(name) for name in ("Bea", "Carlo", "Dino")]
    erase = deletion.erase

    def fail_for_carlo(member, by):
        erase(member, by)
        if member.display_name == "Carlo":
            raise OSError("carlo@example.org")

    monkeypatch.setattr(deletion, "erase", fail_for_carlo)

    answer = delete(panel, "bulk", *members)

    assert "2 accounts were deleted: Bea, Dino." in answer.text
    assert "Carlo: the account was not deleted, because of an error." in answer.text
    assert [is_there(member) for member in members] == [False, True, False]
    assert "OSError" in caplog.text and "carlo@example.org" not in caplog.text


@pytest.mark.parametrize("way", WAYS)
def test_the_question_and_the_answer_say_what_stays_open(ada, panel, way):
    transfer = EventRegistrationFactory(
        event=event_in(5, title="Alps"),
        user=ada,
        status="registered",
        payment_amount=20,
        payment_provider="bank_transfer",
        payment_status="pending",
        payment_reference="ALPS-77",
    )
    past = EventRegistrationFactory(event=event_in(-5), user=ada, status="cancelled")
    LatePayment.objects.create(amount=20, registration=past, provider="stripe", session_id="s-1")
    AidRequestFactory(requester_user=ada, status="open")
    AidRequestFactory(helper=ada, status="accepted")

    question = panel.get(page_of(way, ada)).text
    answer = delete(panel, way, ada).text

    assert "The site waits for a bank transfer for Alps" in question
    assert "arrived late and waits for your decision" in question
    assert "An open request for help of this member is deleted" in question
    assert "Somebody asked this member for help" in question
    assert "A bank transfer with the reference ALPS-77 was expected for Alps." in answer
    assert "A payment still waits for your decision" in answer
    assert "An open request for help of this person was deleted." in answer
    assert "Somebody was waiting for the help of this person" in answer
    transfer.refresh_from_db()
    assert transfer.payment_reference == "ALPS-77"


@pytest.mark.parametrize("way", WAYS)
def test_the_question_says_who_cannot_be_deleted_yet(ada, panel, way):
    EventRegistrationFactory(
        event=event_in(5), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )

    assert "First decide about the refund" in panel.get(page_of(way, ada)).text


@pytest.mark.parametrize("way", WAYS)
def test_nothing_open_gives_no_warning(ada, panel, way):
    assert "If you confirm" not in panel.get(page_of(way, ada)).text
    answer = delete(panel, way, ada).text
    assert "was expected" not in answer and "waits for your decision" not in answer


@pytest.mark.parametrize("way", [*WAYS, "request"])
def test_the_history_says_who_deleted_which_account(ada, boss, panel, way):
    boss_of_boss = ClubUserFactory(is_staff=True, is_superuser=True)
    if way == "request":
        deletion.ask(ada)
        panel.post(reverse("members_deletion", args=[ada.pk]))
    else:
        delete(panel, way, ada)
    assert not is_there(ada)

    deletion.delete(boss.pk, by=boss_of_boss)

    entries = ModelLogEntry.objects.filter(action="members.delete").order_by("pk")
    assert [(entry.user_id, entry.data) for entry in entries] == [
        (boss.pk, {"account": ada.pk}),
        (boss_of_boss.pk, {"account": boss.pk}),
    ]
    # Without the random code of each entry, whose letters can be "ada" too.
    kept = [{**entry, "uuid": ""} for entry in entries.values()]
    assert "ada" not in str(kept).lower()
    browser = Client()
    browser.force_login(boss_of_boss)
    history = browser.get(reverse("wagtailadmin_reports:site_history")).text
    assert f"Deleted the account {ada.pk}" in history


@pytest.mark.parametrize("way", WAYS)
def test_who_had_asked_still_gets_the_last_email(ada, panel, way, mailoutbox):
    deletion.ask(ada)
    mailoutbox.clear()

    delete(panel, way, ada)

    [message] = mailoutbox
    assert message.to == ["ada@example.org"]
    assert not is_there(ada)


@pytest.mark.parametrize("way", WAYS)
def test_to_open_the_page_deletes_nothing(ada, panel, way):
    assert panel.get(page_of(way, ada)).status_code == 200
    assert is_there(ada)


@pytest.mark.parametrize("way", WAYS)
def test_staff_delete_neither_the_owner_of_the_site_nor_themselves(boss, settings, way):
    settings.STAFF_TWO_STEP = "optional"
    helper = ClubUserFactory(is_staff=True)
    helper.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "delete_clubuser"])
    )
    browser = Client()
    browser.force_login(helper)

    delete(browser, way, boss)
    delete(browser, way, helper)

    assert is_there(boss) and is_there(helper)


def test_the_other_admin_has_no_page_of_the_accounts():
    """It would delete them without any of this."""
    assert not admin.site.is_registered(ClubUser)


def test_the_addresses_of_the_account_count(ada, panel):
    EmailAddress.objects.create(user=ada, email="old@example.org", verified=True)
    rows_with_the_address("old@example.org")

    delete(panel, "members", ada)

    assert count_rows() == [0, 0, 0, 0]
