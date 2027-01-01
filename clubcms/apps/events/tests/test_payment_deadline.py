"""
Who never finishes paying does not hold a place for ever.

The registration has a deadline. After it staff decide: the site cancels nothing.
"""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.events.models import EventRegistration, LatePayment
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.tests.test_unpaid_registrations_close import has_heard
from apps.events.utils import announce_promotion, events_area_url, promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
)
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db

DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture()
def treasurer():
    user = ClubUserFactory(username="treasurer", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_eventregistration"])
    )
    return user


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride", max_attendees=4, base_fee=50)


def sign_up(client, event, **data):
    member = ClubUserFactory()
    client.force_login(member)
    client.post(event.url + "register/", {**accepted_conditions(), "guests": 0, **data})
    return EventRegistration.objects.get(user=member)


def unpaid(event, **fields):
    values = {"payment_amount": 50, "payment_expires_at": timezone.now() - DAY, **fields}
    registration = EventRegistrationFactory(event=event, **values)
    NotificationQueue.objects.all().delete()
    return registration


def state(registration):
    registration = EventRegistration.objects.get(pk=registration.pk)
    return registration.status, registration.payment_status


def close(moment, other):
    return abs(moment - other) < timedelta(minutes=5)


# ---------------------------------------------------------------------------
# The deadline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "starts_in, deadline_in",
    [(30 * DAY, 5 * DAY), (3 * DAY, 2 * DAY), (DAY / 2, DAY / 2)],
    ids=["far", "in time for a transfer", "the same day"],
)
def test_a_registration_to_pay_has_a_deadline(client, starts_in, deadline_in):
    event = EventPageFactory(base_fee=50, start_date=timezone.now() + starts_in)

    registration = sign_up(client, event)

    deadline = registration.payment_expires_at
    assert close(deadline, timezone.now() + deadline_in)
    day = date_format(timezone.localtime(deadline))
    notice = NotificationQueue.objects.get(recipient=registration.user)
    assert f"Pay by {day}" in notice.body
    page = client.get(events_area_url("payment_choice", args=[registration.pk])).text
    assert day in page


def test_nothing_to_pay_needs_no_deadline(client, event, shop):
    free = sign_up(client, EventPageFactory())
    EventRegistrationFactory(event=event, guests=2)
    waiting = sign_up(client, event, guests=1)
    shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    in_person = sign_up(client, EventPageFactory(base_fee=50))

    assert waiting.status == "waitlist"
    for registration in (free, waiting, in_person):
        assert registration.payment_expires_at is None
        notice = NotificationQueue.objects.get(recipient=registration.user)
        assert "Pay by" not in notice.body


def test_who_leaves_the_waiting_list_gets_one(event):
    waiting = unpaid(event, status="waitlist", payment_expires_at=None)

    promote_from_waitlist(event)

    waiting.refresh_from_db()
    assert close(waiting.payment_expires_at, timezone.now() + 5 * DAY)
    notice = NotificationQueue.objects.get(recipient=waiting.user, channel="email")
    assert "You can now choose how to pay. Pay by " in notice.body


@pytest.mark.parametrize("payment_status", ["pending", "expired"])
def test_who_gets_a_place_again_has_new_days(event, treasurer, payment_status):
    """Staff moved the registration back to the waiting list after the first deadline."""
    registration = unpaid(event, payment_provider="bank_transfer")
    expire_pending_bank_transfers()
    NotificationQueue.objects.update(status="sent")
    EventRegistration.objects.update(
        status="waitlist", payment_status=payment_status, payment_provider=""
    )

    promote_from_waitlist(event)

    registration.refresh_from_db()
    assert state(registration) == ("registered", "pending")
    assert close(registration.payment_expires_at, timezone.now() + 5 * DAY)
    notice = NotificationQueue.objects.get(recipient=registration.user, channel="email")
    assert "You can now choose how to pay. Pay by " in notice.body

    # If nobody pays this time either, staff hear it again.
    EventRegistration.objects.update(
        payment_expires_at=timezone.now(), payment_provider="bank_transfer"
    )
    expire_pending_bank_transfers()
    expire_pending_bank_transfers()
    assert NotificationQueue.objects.filter(recipient=treasurer).count() == 2


def test_who_paid_before_the_second_place_keeps_everything(event):
    registration = unpaid(event, status="waitlist", payment_status="paid")
    before = registration.payment_expires_at

    promote_from_waitlist(event)

    registration.refresh_from_db()
    assert state(registration) == ("registered", "paid")
    assert registration.payment_expires_at == before


def test_a_payment_that_arrives_together_with_the_place_stays(event):
    registration = unpaid(event)
    EventRegistration.objects.update(payment_status="paid")

    announce_promotion(registration)  # read before the payment

    assert state(registration) == ("registered", "paid")


def test_who_registers_on_the_last_day_and_does_not_pay(client, treasurer, hourly_job):
    """The deadline is the start of the event: until then nobody is late."""
    event = EventPageFactory(base_fee=50, start_date=timezone.now() + DAY / 2)
    registration = sign_up(client, event)
    NotificationQueue.objects.all().delete()
    event.start_date = timezone.now()
    event.save()
    EventRegistration.objects.update(payment_expires_at=event.start_date)

    hourly_job()
    hourly_job()

    assert state(registration) == ("registered", "expired")
    notice = NotificationQueue.objects.get()
    assert notice.recipient == treasurer
    assert notice.title.startswith("Overdue payment")


def test_a_transfer_starts_its_own_days(client, event):
    registration = sign_up(client, event)
    soon = timezone.now() + DAY
    EventRegistration.objects.update(payment_expires_at=soon)

    client.post(
        events_area_url("payment_choice", args=[registration.pk]), {"provider": "bank_transfer"}
    )

    registration.refresh_from_db()
    assert registration.payment_reference
    assert close(registration.payment_expires_at, timezone.now() + 5 * DAY)


def test_choosing_the_transfer_again_gives_no_more_days(client, event):
    """Also if the person went to the card in between, and the reference is an old one."""
    registration = sign_up(client, event)
    soon = timezone.now() + DAY
    EventRegistration.objects.update(
        payment_expires_at=soon, payment_reference="EVT-00042-A7B3", payment_provider="stripe"
    )

    client.post(
        events_area_url("payment_choice", args=[registration.pk]), {"provider": "bank_transfer"}
    )

    registration.refresh_from_db()
    assert registration.payment_provider == "bank_transfer"
    assert registration.payment_reference == "EVT-00042-A7B3"
    assert registration.payment_expires_at == soon


def test_who_goes_back_to_a_late_transfer_has_no_new_days(client, event):
    registration = unpaid(
        event, payment_status="expired", payment_provider="stripe", payment_reference="EVT-1"
    )
    client.force_login(registration.user)

    page = client.post(
        events_area_url("payment_choice", args=[registration.pk]), {"provider": "bank_transfer"}
    )

    before = registration.payment_expires_at
    registration.refresh_from_db()
    assert registration.payment_expires_at == before
    assert registration.is_overdue
    assert "If your bank transfer has already left, you have nothing to do" in page.text


# ---------------------------------------------------------------------------
# The hourly job
# ---------------------------------------------------------------------------


def test_older_registrations_get_a_deadline_from_now(event, shop, hourly_job):
    registration = unpaid(event, payment_expires_at=None)
    EventRegistration.objects.update(registered_at=timezone.now() - 90 * DAY)

    assert hourly_job() == 0

    registration.refresh_from_db()
    assert registration.payment_status == "pending"
    assert close(registration.payment_expires_at, timezone.now() + 5 * DAY)


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "waitlist"},
        {"status": "cancelled"},
        {"payment_status": "paid"},
        {"payment_amount": 0},
    ],
    ids=["waiting", "cancelled", "paid", "free"],
)
def test_who_has_nothing_to_pay_gets_no_deadline_later(event, hourly_job, fields):
    if fields == {"status": "waitlist"}:  # Or the job would give the free place.
        event.max_attendees = 0
        event.save()
    registration = unpaid(event, payment_expires_at=None, **fields)

    hourly_job()

    registration.refresh_from_db()
    assert registration.payment_expires_at is None


def test_the_job_gives_no_deadline_if_people_pay_in_person(event, shop, hourly_job):
    shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    registration = unpaid(event, payment_expires_at=None)

    hourly_job()

    registration.refresh_from_db()
    assert registration.payment_expires_at is None


def test_the_job_leaves_events_that_are_over_alone(hourly_job):
    event = EventPageFactory(start_date=timezone.now() - DAY, base_fee=50)
    registration = unpaid(event, payment_expires_at=None)

    hourly_job()

    registration.refresh_from_db()
    assert registration.payment_expires_at is None


@pytest.mark.parametrize("provider", ["", "stripe", "paypal"])
def test_staff_hear_about_who_never_paid(treasurer, hourly_job, provider):
    """The site was off at the deadline, and the event has started in the meantime."""
    event = EventPageFactory(
        title="Winter ride", base_fee=50, start_date=timezone.now() - DAY / 24
    )
    registration = unpaid(event, payment_provider=provider)

    hourly_job()
    hourly_job()

    assert state(registration) == ("registered", "expired")
    notice = NotificationQueue.objects.get()
    assert notice.recipient == treasurer
    assert notice.title == "Overdue payment: Winter ride"
    assert "has paid nothing" in notice.body
    assert date_format(timezone.localtime(registration.payment_expires_at)) in notice.body
    assert notice.url == reverse("events_transfer_decision", args=[registration.pk])


def test_a_payment_in_doubt_is_not_overdue(event, treasurer):
    registration = unpaid(event, payment_provider="paypal", payment_session_id="ORDER-1")
    LatePayment.objects.create(
        provider="paypal", session_id="ORDER-1", reason="unverified", registration=registration
    )

    # Until PayPal answers.
    assert expire_pending_bank_transfers() == 0

    assert state(registration) == ("registered", "pending")


# ---------------------------------------------------------------------------
# The decision of staff
# ---------------------------------------------------------------------------


def test_staff_find_it_and_mark_it_as_paid(client, event, treasurer):
    registration = unpaid(event, payment_status="expired", payment_provider="stripe")
    has_heard(registration, registration.payment_expires_at)
    client.force_login(treasurer)
    url = reverse("events_transfer_decision", args=[registration.pk])

    assert url in client.get(reverse("eventregistrations:index"), {"overdue": "true"}).text
    page = client.get(url).text
    assert "The person has paid nothing on the site." in page
    assert "Payment received" in page
    assert "transfer" not in page.split("help-info")[1].split("</form>")[0].lower()
    client.post(url, {"decision": "received"})

    registration.refresh_from_db()
    assert (registration.payment_status, registration.payment_provider) == ("paid", "")


def test_staff_cancel_it_and_the_person_hears_why(client, event, treasurer):
    registration = unpaid(event, payment_status="expired")
    client.force_login(treasurer)

    client.post(
        reverse("events_transfer_decision", args=[registration.pk]), {"decision": "cancel"}
    )

    assert state(registration) == ("cancelled", "expired")
    notice = NotificationQueue.objects.get(recipient=registration.user)
    assert notice.title == "Payment expired: Winter ride"
    assert notice.body.startswith("Your payment for Winter ride was not received in time.")


def test_a_guest_hears_why_too(client, event, treasurer, mailoutbox):
    registration = unpaid(event, payment_status="expired", user=None, email="guest@example.org")
    mailoutbox.clear()
    client.force_login(treasurer)

    client.post(
        reverse("events_transfer_decision", args=[registration.pk]), {"decision": "cancel"}
    )

    [mail] = mailoutbox
    assert "Your payment for Winter ride was not received in time." in " ".join(mail.body.split())
    assert "bank transfer" not in mail.body.lower()
