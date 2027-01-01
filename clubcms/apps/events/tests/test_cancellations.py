"""
A registration that staff cancel, however they do it.

The person hears about it and the places go to the waiting list.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ

from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import close_stripe_checkout, record_payment
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db


@pytest.fixture()
def staff(client):
    user = ClubUserFactory(username="secretary", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(
            codename__in=[
                "access_admin",
                "change_eventregistration",
                "delete_eventregistration",
            ]
        )
    )
    client.force_login(user)
    return user


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride", max_attendees=2)


def register(event, **fields):
    registration = EventRegistrationFactory(event=event, **fields)
    NotificationQueue.objects.all().delete()
    return registration


def status(registration):
    return EventRegistration.objects.get(pk=registration.pk).status


def notices(user):
    return NotificationQueue.objects.filter(recipient=user)


def edit(client, registration, **changes):
    """Save the form of the admin with some fields changed."""
    values = {
        name: value
        for name, value in model_to_dict(registration).items()
        if value is not None and value is not False
    }
    url = reverse("eventregistrations:edit", args=[registration.pk])
    response = client.post(url, {**values, **changes})
    assert response.status_code == 302, response.context["form"].errors
    return response


def cancel_in_form(client, registration):
    edit(client, registration, status="cancelled")


def delete(client, registration):
    client.post(reverse("eventregistrations:delete", args=[registration.pk]))


BY_CARD = {"payment_provider": "stripe", "payment_session_id": "cs_1", "payment_id": "pi_1"}


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize(
    "payment",
    [
        {"payment_status": "paid", "paid_amount": 50, **BY_CARD},
        {"payment_status": "paid", "payment_provider": "bank_transfer"},
        {"payment_status": "paid"},
    ],
    ids=["by card", "by transfer", "in cash"],
)
def test_a_registration_with_money_stays(client, event, staff, payment, method):
    """Or nobody would decide about the refund, and nobody could write it down."""
    registration = register(event, payment_amount=50, **payment)
    form = reverse("eventregistrations:edit", args=[registration.pk])

    answer = getattr(client, method)(
        reverse("eventregistrations:delete", args=[registration.pk]), follow=True
    )

    assert answer.redirect_chain == [(form, 302)]
    assert "cannot be deleted: the club has received 50.00 € for it" in answer.text
    assert status(registration) == "registered"
    assert not notices(registration.user).exists()

    # As the message says: after the refund it can go, and the book still has the money.
    edit(client, EventRegistration.objects.get(pk=registration.pk), payment_status="refunded")
    delete(client, registration)
    assert not EventRegistration.objects.filter(pk=registration.pk).exists()
    assert [int(row.amount) for row in MoneyMovement.objects.order_by("pk")] == [50, -50]


def test_money_that_waits_for_a_decision_stops_the_deletion_too(client, event, staff):
    registration = register(event, payment_amount=50)
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=20)

    delete(client, registration)

    assert status(registration) == "registered"
    assert LatePayment.objects.get().registration == registration


def test_who_cannot_open_the_form_goes_back_to_the_list(client, event, staff):
    staff.user_permissions.remove(Permission.objects.get(codename="change_eventregistration"))
    registration = register(event, payment_amount=50, payment_status="paid")

    answer = client.get(reverse("eventregistrations:delete", args=[registration.pk]), follow=True)

    assert answer.redirect_chain == [(reverse("eventregistrations:index"), 302)]
    assert "cannot be deleted" in answer.text


def test_a_registration_made_to_try_the_site_can_go(client, event, staff):
    """The payment had the test keys, so no money has moved."""
    registration = register(event, payment_amount=50)
    record_payment(
        "stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=50, is_test=True
    )

    delete(client, registration)

    assert not EventRegistration.objects.filter(pk=registration.pk).exists()


WAYS = pytest.mark.parametrize("cancel", [cancel_in_form, delete], ids=["form", "deletion"])


@WAYS
def test_the_person_hears_and_the_waiting_list_moves(client, event, staff, cancel):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")
    person = registration.user

    cancel(client, registration)

    left = EventRegistration.objects.filter(pk=registration.pk).first()
    assert left is None or left.status == "cancelled"
    assert status(waiting) == "registered"
    notice = notices(person).get()
    assert notice.title == "Registration cancelled: Winter ride"
    assert "bank transfer" not in notice.body
    assert notices(waiting.user).get().notification_type == "waitlist_promoted"


@WAYS
def test_a_guest_hears_too(client, event, staff, cancel, mailoutbox):
    registration = register(event, user=None, email="guest@example.org")
    mailoutbox.clear()

    cancel(client, registration)

    [mail] = mailoutbox
    assert mail.to == ["guest@example.org"]
    assert mail.subject == "Registration cancelled: Winter ride"
    html = mail.alternatives[0].content
    assert "has cancelled your registration" in html
    assert "bank transfer" not in html


@WAYS
def test_who_was_waiting_hears_too(client, event, staff, cancel):
    registration = register(event, status="waitlist")

    cancel(client, registration)

    assert notices(registration.user).get().title == "Registration cancelled: Winter ride"


@WAYS
def test_an_overdue_transfer_is_the_reason_in_every_way(client, event, staff, cancel):
    registration = register(
        event,
        payment_status="expired",
        payment_provider="bank_transfer",
        payment_amount=50,
        payment_expires_at=timezone.now(),
    )

    cancel(client, registration)

    notice = notices(registration.user).get()
    assert notice.title == "Payment expired: Winter ride"


@WAYS
def test_nobody_hears_twice(client, event, staff, cancel):
    registration = register(event, status="cancelled")

    cancel(client, registration)

    assert not NotificationQueue.objects.exists()


@WAYS
def test_nothing_happens_after_the_event(client, staff, cancel):
    event = EventPageFactory(start_date=timezone.now() - timedelta(days=2), max_attendees=1)
    registration = register(event)
    waiting = register(event, status="waitlist")

    cancel(client, registration)

    assert status(waiting) == "waitlist"
    assert not NotificationQueue.objects.exists()


def test_fewer_guests_free_places_too(client, event, staff):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")

    edit(client, registration, guests=0)

    assert status(waiting) == "registered"
    assert not notices(registration.user).exists()


def test_a_registration_moved_to_another_event_frees_its_places(client, event, staff):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")

    edit(client, registration, event=EventPageFactory().pk)

    assert status(waiting) == "registered"


def test_another_change_tells_nobody(client, event, staff):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")

    edit(client, registration, notes="Vegetarian")

    assert status(waiting) == "waitlist"
    assert not NotificationQueue.objects.exists()


def test_the_form_warns_about_too_many_people(client, event, staff):
    register(event, guests=1)
    waiting = register(event, status="waitlist")

    response = edit(client, waiting, status="registered")

    assert status(waiting) == "registered"
    page = client.get(response.url).text
    assert "more people than places: 3 people, 2 places" in page


def test_the_form_does_not_warn_while_there_is_room(client, event, staff):
    waiting = register(event, status="waitlist")

    response = edit(client, waiting, status="registered")

    assert "more people than places" not in client.get(response.url).text


def test_a_deleted_account_leaves_its_places(event, django_capture_on_commit_callbacks):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")

    with django_capture_on_commit_callbacks(execute=True):
        registration.user.delete()

    assert status(waiting) == "registered"


def test_a_deleted_event_has_no_waiting_list(event, django_capture_on_commit_callbacks):
    register(event)

    with django_capture_on_commit_callbacks(execute=True):
        event.delete()

    assert not EventRegistration.objects.exists()


# ---------------------------------------------------------------------------
# The card payment that is still open
# ---------------------------------------------------------------------------


def open_checkouts():
    return [
        job.task["args"]
        for job in OrmQ.objects.all()
        if job.task["func"] == "apps.events.payment.close_stripe_checkout"
    ]


@pytest.mark.parametrize(
    "fields, closed",
    [
        ({"payment_provider": "stripe", "payment_session_id": "cs_1"}, [("cs_1",)]),
        (
            {
                "payment_provider": "stripe",
                "payment_session_id": "cs_1",
                "payment_status": "paid",
            },
            [],
        ),
        ({"payment_provider": "paypal", "payment_session_id": "ORDER-1"}, []),
        ({}, []),
    ],
    ids=["open", "paid", "paypal", "none"],
)
def test_a_cancelled_registration_closes_the_card_payment(event, fields, closed):
    registration = register(event, payment_amount=50, **fields)

    assert cancel_registration(registration.pk)

    assert open_checkouts() == closed


@patch("stripe.checkout.Session.expire")
def test_the_job_closes_it_on_stripe(expire, payment_settings):
    close_stripe_checkout("cs_1")

    expire.assert_called_once_with("cs_1")


@patch("stripe.checkout.Session.retrieve", side_effect=RuntimeError("down"))
@patch("stripe.checkout.Session.expire", side_effect=RuntimeError("already complete"))
def test_a_payment_that_cannot_be_closed_stops_nothing(expire, retrieve, payment_settings):
    close_stripe_checkout("cs_1")


def test_the_member_who_cancels_gets_no_message(client, event, events_area_page):
    registration = register(event, guests=1)
    waiting = register(event, status="waitlist")
    client.force_login(registration.user)

    client.post(events_area_url("cancel", args=[registration.pk]))

    assert status(registration) == "cancelled"
    assert status(waiting) == "registered"
    assert not notices(registration.user).exists()
