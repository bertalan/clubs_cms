"""After an event the notes go, and a year later the guests and the names of who came along."""

from datetime import datetime, time, timedelta

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.log_actions import log
from wagtail.models import Locale, ModelLogEntry

from apps.core.schedules import JOBS
from apps.events.models import EventRegistration, LatePayment
from apps.events.tests.test_seats import form_data
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
)
from apps.members.models import ClubUser

pytestmark = pytest.mark.django_db

PRIVATE = ("Ada", "Rossi", "ada@example.org", "Bea", "333 111", "peanuts")


def midnight():
    return timezone.make_aware(datetime.combine(timezone.localdate(), time.min))


def run():
    return import_string(JOBS["clean-past-registrations"].func)()


def an_event(start, end=None):
    """The days from the last midnight."""
    return EventPageFactory(
        start_date=midnight() + timedelta(days=start),
        end_date=None if end is None else midnight() + timedelta(days=end),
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

    assert run()["notes"] == int(empty)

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
    postponed.start_date = midnight() + timedelta(days=20)
    postponed.save()
    member, guest = EventRegistrationFactory(event=event, notes="peanuts"), a_guest(event)

    assert run() == {"notes": 0, "guests": 0, "companions": 0}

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

    assert run() == {"notes": 1, "guests": 1, "companions": 0}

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
    assert run() == {"notes": 0, "guests": 0, "companions": 0}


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


# ---------------------------------------------------------------------------
# Who came along with somebody who has an account
# ---------------------------------------------------------------------------

COMPANIONS = {
    "guest_names": "Yorick Vane\nXanthe Vane",
    "passenger_first_name": "Zelda",
    "passenger_last_name": "Quux",
    "passenger_email": "zelda@example.org",
    "passenger_phone": "+39 555 777",
    "passenger_emergency_contact": "Mum of Zelda +39 555 777",
}


def of_a_member(event, **fields):
    """With a passenger who is not a member. The notes have already been emptied."""
    return a_guest(event, **{"user": ClubUserFactory(), "notes": "", **COMPANIONS, **fields})


def row_of(registration):
    return EventRegistration.objects.filter(pk=registration.pk).values().get()


@pytest.mark.parametrize(
    "payment",
    [
        {},
        {
            "payment_status": "paid", "payment_provider": "stripe", "payment_id": "pi_123",
            "payment_session_id": "cs_1", "payment_reference": "EVT-1", "payment_amount": 25,
        },
    ],
    ids=["free", "paid"],
)  # fmt: skip
def test_who_came_along_goes_and_the_rest_stays(payment, mailoutbox):
    linked = ClubUserFactory()
    registration = of_a_member(an_event(-380), passenger_member=linked, **payment)
    before = row_of(registration)
    accounts = list(ClubUser.objects.order_by("pk").values())
    mailoutbox.clear()

    assert run() == {"notes": 0, "guests": 0, "companions": 1}

    after = row_of(registration)
    assert after == {**before, **dict.fromkeys(COMPANIONS, "")}
    assert (after["guests"], after["has_passenger"]) == (1, True)
    assert (after["first_name"], after["passenger_member_id"]) == ("Ada", linked.pk)
    assert list(ClubUser.objects.order_by("pk").values()) == accounts
    assert not mailoutbox
    # The next night there is nothing left to do.
    assert run() == {"notes": 0, "guests": 0, "companions": 0}


@pytest.mark.parametrize("name", COMPANIONS)
def test_each_name_and_contact_goes_also_alone(name):
    others = {other: "" for other in COMPANIONS if other != name}
    registration = of_a_member(an_event(-900), **others)

    assert run()["companions"] == 1

    assert row_of(registration)[name] == ""


@pytest.mark.parametrize(
    "start, end",
    [(30, None), (0, None), (-360, None), (-364, None), (-380, -360), (-900, 5)],
    ids=["coming", "today", "this year", "almost a year ago", "ended this year", "going on"],
)
def test_who_came_along_stays_for_12_months(start, end):
    registration = of_a_member(an_event(start, end), payment_amount=25)
    before = row_of(registration)

    assert run() == {"notes": 0, "guests": 0, "companions": 0}

    assert row_of(registration) == before


def test_who_came_along_stays_while_one_language_is_not_over():
    event = an_event(-400)
    italian, _created = Locale.objects.get_or_create(language_code="it")
    postponed = event.copy_for_translation(italian, copy_parents=True)
    postponed.start_date = midnight() + timedelta(days=20)
    postponed.save()
    registration = of_a_member(event)

    assert run()["companions"] == 0

    row = row_of(registration)
    assert {name: row[name] for name in COMPANIONS} == COMPANIONS


def where_the_companions_are():
    """Every table of the site with a name or a contact of who came along."""
    words = ("Yorick", "Xanthe", "Vane", "Zelda", "Quux", "zelda@example.org", "555 777")
    return {
        model._meta.label
        for model in apps.get_models()
        if any(word in str(list(model._base_manager.values())) for word in words)
    }


def test_no_other_table_has_a_copy_of_who_came_along(client):
    """From the public form to the panel of staff, with a price and a cancellation."""
    event = EventPageFactory(base_fee=25, max_attendees=10)
    client.force_login(ClubUserFactory())
    data = {**form_data(guests=2, has_passenger=True), **COMPANIONS, **accepted_conditions()}
    assert client.post(event.url + "register/", data).status_code == 302
    registration = EventRegistration.objects.get()

    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    address = reverse("eventregistrations:edit", args=[registration.pk])
    form = client.get(address).context["form"]
    # A browser does not send empty choices and unchecked boxes.
    values = {field.html_name: field.value() for field in form}
    data = {k: v for k, v in values.items() if v is not None and v is not False}
    assert client.post(address, {**data, "status": "cancelled"}).status_code == 302
    assert ModelLogEntry.objects.filter(object_id=str(registration.pk)).exists()
    assert where_the_companions_are() == {"events.EventRegistration"}

    event.start_date = midnight() - timedelta(days=380)
    event.save()
    assert run()["companions"] == 1

    assert where_the_companions_are() == set()
    registration.refresh_from_db()
    assert (registration.guests, registration.seats, registration.payment_amount) == (2, 4, 100)


def test_the_job_runs_every_day():
    job = JOBS["clean-past-registrations"]
    assert job.at and job.weekday is None
