"""After an event the notes go, and a year later the guests without an account."""

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.log_actions import log
from wagtail.models import Locale, ModelLogEntry

from apps.core.schedules import JOBS
from apps.events.models import EventRegistration, LatePayment
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory

pytestmark = pytest.mark.django_db

MIDNIGHT = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
PRIVATE = ("Ada", "Rossi", "ada@example.org", "Bea", "333 111", "peanuts")


def run():
    return import_string(JOBS["clean-past-registrations"].func)()


def an_event(start, end=None):
    """The days from the last midnight."""
    return EventPageFactory(
        start_date=MIDNIGHT + timedelta(days=start),
        end_date=None if end is None else MIDNIGHT + timedelta(days=end),
    )


def a_guest(event, **fields):
    return EventRegistrationFactory(
        **{
            "event": event,
            "user": None,
            "email": "ada@example.org",
            "first_name": "Ada",
            "last_name": "Rossi",
            "guests": 1,
            "guest_names": "Bea",
            "notes": "peanuts",
            "status": "confirmed",
            "has_passenger": True,
            "passenger_first_name": "Bea",
            "passenger_phone": "333 111",
            "passenger_emergency_contact": "Ada 333 111",
            **fields,
        }
    )


def notes_of(registration):
    return EventRegistration.objects.values_list("notes", flat=True).get(pk=registration.pk)


# ---------------------------------------------------------------------------
# The notes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start, end, empty",
    [
        (5, None, False),
        (0, None, False),
        (0, 0, False),
        (-3, 1, False),
        (-3, 0, False),
        (-3, -0.1, True),
        # A weekend, and nobody wrote when it ends.
        (-2.9, None, False),
        (-3.1, None, True),
        (-900, None, True),
    ],
)
def test_the_notes_go_when_the_event_is_over(start, end, empty):
    registration = EventRegistrationFactory(event=an_event(start, end), notes="peanuts")

    assert run() == {"notes": int(empty), "guests": 0}

    assert notes_of(registration) == ("" if empty else "peanuts")


@pytest.mark.parametrize("status", ["registered", "confirmed", "cancelled", "waitlist"])
def test_only_the_notes_go_and_nobody_gets_a_message(status, mailoutbox):
    registration = EventRegistrationFactory(
        event=an_event(-10), status=status, notes="peanuts", guests=1, guest_names="Bea"
    )
    row = EventRegistration.objects.filter(pk=registration.pk).values()
    before = row.get()
    mailoutbox.clear()

    run()

    assert row.get() == {**before, "notes": ""}
    assert not mailoutbox


def test_an_event_is_over_when_it_is_over_in_every_language():
    """A page detached from its translations keeps the date that staff wrote there."""
    event = an_event(-400)
    italian, _created = Locale.objects.get_or_create(language_code="it")
    postponed = event.copy_for_translation(italian, copy_parents=True)
    postponed.start_date = MIDNIGHT + timedelta(days=20)
    postponed.save()
    member, guest = EventRegistrationFactory(event=event, notes="peanuts"), a_guest(event)

    assert run() == {"notes": 0, "guests": 0}

    assert notes_of(member) == notes_of(guest) == "peanuts"


# ---------------------------------------------------------------------------
# The guests without an account
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start, end, there",
    [(-380, None, False), (-360, None, True), (-380, -360, True), (30, None, True)],
    ids=["over a year ago", "this year", "ended this year", "coming"],
)
def test_a_guest_goes_12_months_after_the_event(start, end, there):
    guest = a_guest(an_event(start, end))

    assert run()["guests"] == int(not there)

    assert EventRegistration.objects.filter(pk=guest.pk).exists() is there


def test_who_has_an_account_is_not_a_guest():
    registration = a_guest(an_event(-900), user=ClubUserFactory())

    assert run() == {"notes": 1, "guests": 0}

    registration.refresh_from_db()
    assert (registration.first_name, registration.passenger_phone) == ("Ada", "333 111")


@pytest.mark.parametrize(
    "payment",
    [
        {"payment_status": "paid", "payment_provider": "stripe", "payment_id": "pi_123"},
        {"payment_status": "refunded", "payment_id": "pi_123", "payment_amount": 0},
        {"payment_status": "pending", "payment_provider": "bank_transfer"},
    ],
    ids=["paid", "refunded", "never arrived"],
)
def test_the_payment_of_a_guest_stays_without_the_person(payment):
    passenger = ClubUserFactory()
    guest = a_guest(
        an_event(-900),
        **{
            "payment_amount": 25,
            "payment_reference": "EVT-1",
            "payment_session_id": "cs_1",
            "passenger_member": passenger,
            **payment,
        },
    )
    late = LatePayment.objects.create(provider="stripe", session_id="cs_2", registration=guest)
    log(guest, "wagtail.edit")

    assert run() == {"notes": 1, "guests": 1}

    row = EventRegistration.objects.filter(pk=guest.pk).values().get()
    assert (row["payment_reference"], row["payment_session_id"]) == ("EVT-1", "cs_1")
    assert row["payment_status"] == payment["payment_status"]
    assert (row["status"], row["guests"], row["has_passenger"]) == ("confirmed", 1, True)
    assert row["passenger_member_id"] is None
    for private in PRIVATE:
        assert private not in str(row)
        assert private not in str(list(ModelLogEntry.objects.values()))
    late.refresh_from_db()
    assert late.registration == guest
    passenger.refresh_from_db()

    # The next night there is nothing left to do.
    assert run() == {"notes": 0, "guests": 0}


def test_the_log_of_the_admin_forgets_a_deleted_guest(caplog, mailoutbox):
    guest = a_guest(an_event(-900))
    log(guest, "wagtail.edit")
    mailoutbox.clear()

    with caplog.at_level("INFO"):
        run()

    assert [entry.label for entry in ModelLogEntry.objects.all()] == [""]
    assert "ada@example.org" not in caplog.text
    assert not mailoutbox


def test_many_guests_go_in_one_night(monkeypatch):
    monkeypatch.setattr("apps.events.retention.BATCH", 2)
    event = an_event(-900)
    for _number in range(3):
        a_guest(event)
    a_guest(event, payment_amount=25)

    assert run()["guests"] == 4

    assert EventRegistration.objects.count() == 1


def test_the_job_runs_every_day():
    job = JOBS["clean-past-registrations"]
    assert job.at and job.weekday is None
