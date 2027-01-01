"""
What staff have to decide about a payment, beyond the money that arrives too late.

A person gives up a registration that is paid, a page of the admin is open while a payment
arrives, and the site gives a place by hand.
"""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import record_payment
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture()
def treasurer():
    user = ClubUserFactory(username="treasurer", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(
            codename__in=["access_admin", "change_eventregistration", "delete_eventregistration"]
        )
    )
    return user


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride", max_attendees=2, base_fee=50)


def register(event, **fields):
    registration = EventRegistrationFactory(event=event, **{"payment_amount": 50, **fields})
    NotificationQueue.objects.all().delete()
    return registration


PAID = {
    "card": {
        "payment_status": "paid",
        "payment_provider": "stripe",
        "payment_session_id": "cs_1",
        "payment_id": "pi_1",
        "paid_amount": 50,
    },
    "transfer": {
        "payment_status": "paid",
        "payment_provider": "bank_transfer",
        "payment_reference": "EVT-1",
    },
    "cash": {"payment_status": "paid"},
}


def tasks(user):
    return NotificationQueue.objects.filter(recipient=user, notification_type="staff_task")


def cancel(client, registration):
    client.force_login(registration.user)
    return client.post(events_area_url("cancel", args=[registration.pk]), follow=True)


# ---------------------------------------------------------------------------
# The person gives up a registration that is paid
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "way, number", [("card", "pi_1"), ("transfer", "EVT-1"), ("cash", "Paid outside the site")]
)
def test_staff_decide_about_the_refund(client, event, treasurer, way, number):
    registration = register(event, **PAID[way])

    page = cancel(client, registration).text

    assert "the club knows it and decides about the refund" in page
    notice = tasks(treasurer).get()
    assert notice.title == "Payment to check: Winter ride"
    assert "paid 50.00 €" in notice.body
    assert notice.url == reverse("events_late_payments")
    assert not NotificationQueue.objects.filter(recipient=registration.user).exists()

    client.force_login(treasurer)
    assert "1 payment waits for your decision" in client.get(reverse("wagtailadmin_home")).text
    listed = client.get(notice.url).text
    assert number in listed
    assert "paid and then cancelled" in listed

    late = LatePayment.objects.get()
    client.post(notice.url, {"payment": late.pk, "decision": "refunded"})
    registration.refresh_from_db()
    assert (registration.status, registration.payment_status) == ("cancelled", "refunded")


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_status": "pending"},
        {"payment_status": "refunded"},
        {"payment_status": "paid", "payment_provider": "free", "payment_amount": 0},
    ],
    ids=["not paid", "refunded", "free"],
)
def test_without_money_there_is_nothing_to_decide(client, event, treasurer, fields):
    page = cancel(client, register(event, **fields)).text

    assert "decides about the refund" not in page
    assert not LatePayment.objects.exists()
    assert not tasks(treasurer).exists()


def test_two_people_who_paid_by_transfer_are_two_decisions(client, event, treasurer):
    for registration in [register(event, **PAID["transfer"]) for _person in range(2)]:
        cancel(client, registration)

    assert LatePayment.objects.waiting().count() == 2
    assert tasks(treasurer).count() == 2


def test_a_second_cancellation_asks_again_only_after_a_decision(client, event, treasurer):
    """Staff gave the place back, and the person changes their mind again."""
    registration = register(event, **PAID["card"])

    def give_back_and_cancel():
        EventRegistration.objects.filter(pk=registration.pk).update(status="registered")
        cancel(client, registration)

    cancel(client, registration)
    give_back_and_cancel()
    assert LatePayment.objects.count() == 1

    LatePayment.objects.update(decision="kept")
    give_back_and_cancel()
    assert LatePayment.objects.waiting().count() == 1
    assert tasks(treasurer).count() == 2


def test_when_staff_cancel_they_know_already(event, treasurer):
    cancel_registration(register(event, **PAID["card"]).pk)

    assert not LatePayment.objects.exists()


def test_a_deleted_account_can_have_money_with_the_club(
    event, treasurer, django_capture_on_commit_callbacks
):
    registration = register(event, **PAID["transfer"])

    with django_capture_on_commit_callbacks(execute=True):
        registration.user.delete()

    late = LatePayment.objects.get()
    assert (late.registration, late.payment_id, late.event_title) == (None, "EVT-1", "Winter ride")
    assert tasks(treasurer).count() == 1


@pytest.mark.parametrize("way", PAID)
def test_a_deleted_account_does_not_repeat_the_question(
    client, event, treasurer, django_capture_on_commit_callbacks, way
):
    """The person cancelled, staff gave the place back, and then the account goes."""
    registration = register(event, **PAID[way])
    cancel(client, registration)
    EventRegistration.objects.filter(pk=registration.pk).update(status="registered")

    with django_capture_on_commit_callbacks(execute=True):
        registration.user.delete()

    assert LatePayment.objects.waiting().count() == 1
    assert tasks(treasurer).count() == 1


@pytest.mark.parametrize("way", PAID)
def test_a_deleted_account_asks_again_after_a_decision(
    client, event, django_capture_on_commit_callbacks, way
):
    registration = register(event, **PAID[way])
    cancel(client, registration)
    LatePayment.objects.update(decision="kept")
    EventRegistration.objects.filter(pk=registration.pk).update(status="registered")

    with django_capture_on_commit_callbacks(execute=True):
        registration.user.delete()

    assert LatePayment.objects.waiting().count() == 1


def test_a_deleted_event_asks_nothing(event, treasurer, django_capture_on_commit_callbacks):
    register(event, **PAID["card"])

    with django_capture_on_commit_callbacks(execute=True):
        event.delete()

    assert not LatePayment.objects.exists()


@pytest.mark.by_hand
@pytest.mark.parametrize("session", ["", "cs_1"])
def test_the_migration_can_go_back(event, session):
    for _person in range(2):
        LatePayment.objects.create(
            provider="bank_transfer", session_id=session, payment_id="EVT-1", reason="cancelled"
        )
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    MigrationExecutor(connection).migrate([("events", "0010_notes_help_text")])

    assert LatePayment.objects.filter(payment_id="EVT-1").count() == 2


# ---------------------------------------------------------------------------
# A page of the admin that is open while the site writes
# ---------------------------------------------------------------------------


def open_form(client, registration):
    """The values that the browser of the staff would send back."""
    url = reverse("eventregistrations:edit", args=[registration.pk])
    form = BeautifulSoup(client.get(url).content, "html.parser").select_one("main form[method=POST]")
    values = {}
    for field in form.select("input[name], textarea[name]"):
        if field.get("type") == "checkbox" and not field.has_attr("checked"):
            continue
        values[field["name"]] = field.get("value", "") if field.name == "input" else field.text
    for field in form.select("select[name]"):
        chosen = field.select_one("option[selected]")
        values[field["name"]] = chosen["value"] if chosen else ""
    return url, values


def save(client, url, values, **changes):
    response = client.post(url, {**values, **changes})
    assert response.status_code == 302, response.context["form"].errors
    return client.get(response.url).text


WARNING = "changed while this page was open"


def test_an_old_form_does_not_undo_a_payment(client, event, treasurer):
    registration = register(event, payment_provider="stripe", payment_session_id="cs_1")
    client.force_login(treasurer)
    url, values = open_form(client, registration)
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk)

    page = save(client, url, values, notes="Arrives late", payment_provider="bank_transfer")

    registration.refresh_from_db()
    assert registration.payment_status == "paid"
    assert registration.payment_provider == "stripe"
    assert registration.payment_id == "pi_1"
    assert registration.notes == "Arrives late"
    assert WARNING in page


def test_an_old_form_does_not_bring_back_a_registration(client, event, treasurer):
    registration = register(event)
    client.force_login(treasurer)
    url, values = open_form(client, registration)
    cancel_registration(registration.pk, by_the_person=True)
    NotificationQueue.objects.all().delete()

    page = save(client, url, values, payment_status="paid")

    registration.refresh_from_db()
    assert registration.status == "cancelled"
    # Nobody else touched the payment.
    assert registration.payment_status == "paid"
    assert WARNING in page
    assert not NotificationQueue.objects.exists()


def test_a_form_that_is_up_to_date_changes_everything(client, event, treasurer):
    registration = register(event, payment_expires_at=timezone.now() + timedelta(days=3))
    client.force_login(treasurer)
    url, values = open_form(client, registration)

    page = save(client, url, values, status="confirmed", payment_status="paid", payment_amount="40")

    registration.refresh_from_db()
    assert (registration.status, registration.payment_status) == ("confirmed", "paid")
    assert registration.payment_amount == 40
    assert WARNING not in page


@pytest.mark.parametrize("seen", ["", "[1]", "x", '{"status": 1}'])
def test_a_form_with_a_strange_memory_still_works(client, event, treasurer, seen):
    registration = register(event)
    client.force_login(treasurer)
    url, values = open_form(client, registration)

    save(client, url, {**values, "seen": seen}, notes="Hello")

    registration.refresh_from_db()
    assert registration.notes == "Hello"


# ---------------------------------------------------------------------------
# Staff take somebody off the waiting list by hand
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["registered", "confirmed"])
def test_a_place_given_by_hand_is_announced(client, event, treasurer, status):
    waiting = register(event, status="waitlist")
    client.force_login(treasurer)
    url, values = open_form(client, waiting)

    save(client, url, values, status=status)

    notice = NotificationQueue.objects.get(recipient=waiting.user, channel="email")
    assert notice.notification_type == "waitlist_promoted"
    assert "You can now choose how to pay" in notice.body
    assert "Pay by " in notice.body
    assert notice.url == events_area_url("payment_choice", args=[waiting.pk])
    waiting.refresh_from_db()
    assert waiting.payment_expires_at > timezone.now()


def test_a_guest_hears_about_a_place_given_by_hand(client, event, treasurer, mailoutbox):
    waiting = register(event, status="waitlist", user=None, email="guest@example.org")
    mailoutbox.clear()
    client.force_login(treasurer)
    url, values = open_form(client, waiting)

    save(client, url, values, status="registered")

    [mail] = mailoutbox
    assert mail.to == ["guest@example.org"]
    assert mail.subject == "Registration received: Winter ride"
    assert "Your place is booked" in mail.body


def test_who_had_a_place_already_hears_nothing(client, event, treasurer):
    registration = register(event)
    client.force_login(treasurer)
    url, values = open_form(client, registration)

    save(client, url, values, status="confirmed")

    assert not NotificationQueue.objects.exists()
