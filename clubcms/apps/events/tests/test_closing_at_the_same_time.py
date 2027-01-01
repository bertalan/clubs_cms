"""
The site closes an unpaid registration while something else happens to it.

In its own file: these tests really store what they write, so no fixture can prepare pages in the
transaction of the test. The threads would wait for it for ever.
"""

import time
from copy import copy
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.events import cancellations, ledger
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import record_payment, start_bank_transfer
from apps.events.tests.test_unpaid_registrations_close import has_heard
from apps.events.transfers import close_if_nobody_paid
from apps.factories import EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue
from apps.website.models.settings import PaymentSettings

pytestmark = [pytest.mark.django_db, pytest.mark.by_hand]


@pytest.fixture()
def people(in_threads, monkeypatch):
    """An unpaid registration and two who wait for the only place."""
    monkeypatch.setattr(PaymentSettings, "available_providers", ["stripe"])

    def create():
        event = EventPageFactory(title="Winter ride", max_attendees=1, base_fee=50)
        late = timezone.now() - timedelta(hours=2)
        unpaid = EventRegistrationFactory(event=event, payment_amount=50, payment_expires_at=late)
        waiting = [
            EventRegistrationFactory(event=event, status="waitlist", payment_amount=50)
            for _n in range(2)
        ]
        NotificationQueue.objects.all().delete()
        has_heard(unpaid, late)
        return event, [unpaid, *waiting]

    def delete():
        members = [person.user for person in people]
        event.delete()
        for member in members:
            member.delete()
        LatePayment.objects.all().delete()
        ledger.MoneyMovement.objects.all().delete()
        NotificationQueue.objects.all().delete()

    [(event, people)] = in_threads(create)
    yield people
    in_threads(delete)


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def states(people):
    return [(stored(person).status, stored(person).payment_status) for person in people]


def emails(people):
    queue = NotificationQueue.objects.filter(channel="email")
    return [queue.filter(recipient=person.user).count() for person in people]


def slowly(function, seconds=0.5):
    def slow(*args, **kwargs):
        time.sleep(seconds)
        return function(*args, **kwargs)

    return slow


def test_two_runs_close_it_once(people, in_threads, monkeypatch):
    monkeypatch.setattr(cancellations, "copy", slowly(copy))

    closed = in_threads(*[lambda: close_if_nobody_paid(stored(people[0]))] * 2)

    assert sorted(closed) == [False, True]
    assert [status for status, _payment in states(people)] == [
        "cancelled",
        "registered",
        "waitlist",
    ]
    assert emails(people) == [1, 1, 0]


@pytest.mark.parametrize("first", ["payment", "closing"])
def test_the_payment_and_the_closing_together(people, in_threads, monkeypatch, first):
    """Who takes the registration first decides, and the money is never lost."""
    monkeypatch.setattr(ledger, "provider_received", slowly(ledger.provider_received))
    monkeypatch.setattr(cancellations, "copy", slowly(copy))
    registration = people[0]

    def pay():
        time.sleep(0.2 if first == "closing" else 0)
        record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=50)

    def close():
        time.sleep(0.2 if first == "payment" else 0)
        return cancellations.cancel_registration(registration.pk, by_the_site=True)

    _paid, closed = in_threads(pay, close)

    assert closed == (first == "closing")
    if closed:
        # Somebody else has the place now.
        assert states(people)[:2] == [("cancelled", "paid"), ("registered", "pending")]
        assert LatePayment.objects.get().reason == "no_place"
    else:
        assert states(people)[:2] == [("registered", "paid"), ("waitlist", "pending")]
        assert not LatePayment.objects.exists()


@pytest.mark.parametrize("first", ["transfer", "closing"])
def test_the_choice_of_a_transfer_and_the_closing_together(people, in_threads, monkeypatch, first):
    """Who has the details for the transfer keeps the place."""
    monkeypatch.setattr("apps.events.payment.generate_payment_reference", slowly(lambda _r: "EVT-1"))
    monkeypatch.setattr(cancellations, "copy", slowly(copy))
    registration = people[0]

    def choose():
        time.sleep(0.2 if first == "closing" else 0)
        return start_bank_transfer(stored(registration), PaymentSettings())

    def close():
        time.sleep(0.2 if first == "transfer" else 0)
        return cancellations.cancel_registration(registration.pk, by_the_site=True)

    chosen, closed = in_threads(choose, close)

    assert (chosen, closed) == ((True, False) if first == "transfer" else (False, True))
    assert stored(registration).status == ("registered" if chosen else "cancelled")
    assert stored(registration).payment_reference == ("EVT-1" if chosen else "")
