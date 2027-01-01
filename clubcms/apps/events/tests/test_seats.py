"""The seats of an event count people: the registrant, the guests and the passenger."""

import time
from functools import partial

import pytest
from django.contrib.sessions.models import Session
from django.test import Client
from django.urls import reverse
from django.utils.translation import override

from apps.events.models import EventRegistration, EventRegistrationQuerySet
from apps.events.utils import events_area_url, promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
)
from apps.notifications.models import NotificationQueue
from apps.website.models import EventDetailPage

pytestmark = pytest.mark.django_db


def form_data(guests=0, has_passenger=False, **extra):
    data = {
        **accepted_conditions(),
        "guests": guests,
        "first_name": "Maria",
        "last_name": "Rossi",
        "email": "maria@example.org",
        "form_ts": int(time.time()) - 60,
        **extra,
    }
    if has_passenger:
        data |= {
            "has_passenger": "on",
            "passenger_first_name": "Marco",
            "passenger_last_name": "Verdi",
        }
    return data


def register(client, event, **data):
    return client.post(event.url + "register/", form_data(**data), follow=True)


def status_of(registration):
    return EventRegistration.objects.get(pk=registration.pk).status


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields, people",
    [
        ({}, 1),
        ({"guests": 20}, 21),
        ({"has_passenger": True}, 2),
        ({"guests": 3, "has_passenger": True}, 5),
        # Stored before the form had a minimum.
        ({"guests": -4}, 1),
    ],
)
def test_a_registration_takes_a_seat_for_each_person(fields, people):
    event = EventPageFactory(max_attendees=30)
    registration = EventRegistrationFactory(event=event, **fields)

    assert registration.seats == people
    assert event.confirmed_count == people
    assert event.spots_remaining == 30 - people


def test_only_registered_and_confirmed_people_hold_a_seat():
    event = EventPageFactory(max_attendees=10)
    for status in ("registered", "confirmed", "cancelled", "waitlist"):
        EventRegistrationFactory(event=event, status=status, guests=1)
    EventRegistrationFactory(event=EventPageFactory(), guests=5)

    assert event.confirmed_count == 4


def test_an_event_without_registrations_has_no_people():
    assert EventPageFactory(max_attendees=10).confirmed_count == 0
    # The preview of an event that is not saved yet.
    assert EventDetailPage(max_attendees=10).spots_remaining == 10


def test_the_event_page_shows_people(client):
    event = EventPageFactory(max_attendees=10)
    EventRegistrationFactory(event=event, guests=3)

    html = " ".join(client.get(event.url).text.split())

    assert "6 spots remaining" in html
    assert "4 attendees / 10" in html


def test_the_list_of_staff_shows_the_people(client):
    EventRegistrationFactory(guests=3, has_passenger=True)
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    html = client.get(reverse("eventregistrations:index")).text

    assert "People" in html
    assert ">5<" in "".join(html.split())


# ---------------------------------------------------------------------------
# Registering
# ---------------------------------------------------------------------------


def test_a_group_can_take_the_last_seats(client):
    event = EventPageFactory(max_attendees=5)
    EventRegistrationFactory(event=event, guests=1)

    register(client, event, guests=1, has_passenger=True)

    assert event.registrations.get(email="maria@example.org").status == "registered"
    refused = register(client, event, email="late@example.org")
    assert "This event is full." in refused.text
    assert not event.registrations.filter(email="late@example.org").exists()


def test_a_group_that_does_not_fit_goes_to_the_waiting_list(client):
    event = EventPageFactory(max_attendees=5)
    EventRegistrationFactory(event=event, guests=2)

    response = register(client, event, guests=1, has_passenger=True)

    assert event.registrations.get(email="maria@example.org").status == "waitlist"
    assert event.registrations.holding_seats().seats() == 3
    assert "you are on the waiting list" in response.text


def test_a_group_larger_than_the_event_is_refused(client):
    event = EventPageFactory(max_attendees=5)

    response = register(client, event, guests=5)

    assert response.status_code == 200
    assert "This event has 5 places in all" in response.text
    assert not event.registrations.exists()


def test_no_limit_takes_everyone(client):
    event = EventPageFactory(max_attendees=0)

    register(client, event, guests=20)

    assert event.registrations.get().status == "registered"


def test_the_form_says_how_many_places_are_left(client):
    event = EventPageFactory(max_attendees=5)
    EventRegistrationFactory(event=event, guests=1)

    assert "Places left: 3" in client.get(event.url + "register/").text

    event.max_attendees = 0
    event.save()
    assert "Places left" not in client.get(event.url + "register/").text


def test_registrations_at_the_same_time_stay_in_the_limit(in_threads, monkeypatch):
    def slow_seats(queryset, seats=EventRegistrationQuerySet.seats):
        taken = seats(queryset)
        time.sleep(0.2)
        return taken

    [event] = in_threads(partial(EventPageFactory, max_attendees=3))
    try:
        monkeypatch.setattr(EventRegistrationQuerySet, "seats", slow_seats)
        in_threads(
            *[
                partial(register, Client(), event, guests=1, email=f"{n}@example.org")
                for n in range(4)
            ]
        )
        statuses = sorted(event.registrations.values_list("status", flat=True))
    finally:
        in_threads(event.delete)

    assert statuses == ["registered", "waitlist", "waitlist", "waitlist"]


def test_a_double_click_registers_once(in_threads):
    def create():
        return EventPageFactory(), ClubUserFactory(username="twice")

    def click():
        client = Client()
        client.force_login(member)
        register(client, event)

    [(event, member)] = in_threads(create)
    try:
        in_threads(*[click] * 4)
        count = event.registrations.count()
    finally:
        in_threads(lambda: (event.delete(), member.delete(), clean_up()))

    assert count == 1


def clean_up():
    NotificationQueue.objects.all().delete()
    Session.objects.all().delete()


# ---------------------------------------------------------------------------
# An event over the limit: registrations made when only registrations counted
# ---------------------------------------------------------------------------


def test_an_event_over_the_limit_keeps_working(client, events_area_page):
    event = EventPageFactory(max_attendees=3)
    first = EventRegistrationFactory(event=event, guests=4)
    second = EventRegistrationFactory(event=event)
    waiting = EventRegistrationFactory(event=event, status="waitlist")

    assert event.spots_remaining == 0
    assert "6 attendees / 3" in " ".join(client.get(event.url).text.split())

    # Still over the limit: nobody enters.
    client.force_login(second.user)
    client.post(events_area_url("cancel", args=[second.pk]))
    assert status_of(second) == "cancelled"
    assert status_of(waiting) == "waitlist"
    assert status_of(first) == "registered"

    client.force_login(first.user)
    client.post(events_area_url("cancel", args=[first.pk]))
    assert status_of(waiting) == "registered"


# ---------------------------------------------------------------------------
# The waiting list
# ---------------------------------------------------------------------------


def test_promotion_fills_the_seats_in_order():
    event = EventPageFactory(max_attendees=4)
    EventRegistrationFactory(event=event)
    group, couple, single, last = [
        EventRegistrationFactory(event=event, status="waitlist", guests=guests)
        for guests in (3, 1, 0, 0)
    ]

    promoted = promote_from_waitlist(event)

    # The group does not fit and keeps its turn, the seats go to those who fit.
    assert promoted == [couple, single]
    assert [status_of(r) for r in (group, couple, single, last)] == [
        "waitlist",
        "registered",
        "registered",
        "waitlist",
    ]
    assert event.registrations.holding_seats().seats() == 4


def test_a_cancelled_person_is_not_promoted_from_an_old_copy(client, events_area_page):
    event = EventPageFactory(max_attendees=1)
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    client.force_login(waiting.user)

    client.post(events_area_url("cancel", args=[waiting.pk]))

    assert promote_from_waitlist(event) == []
    assert status_of(waiting) == "cancelled"


def test_who_waits_does_not_pay_until_there_is_a_place(
    client, events_area_page, payment_settings
):
    event = EventPageFactory(max_attendees=2, base_fee=50)
    holder = EventRegistrationFactory(event=event)
    member = ClubUserFactory()
    client.force_login(member)
    NotificationQueue.objects.all().delete()

    response = register(client, event, guests=1)

    registration = event.registrations.get(user=member)
    payment = events_area_url("payment_choice", args=[registration.pk])
    my_registrations = events_area_url("my_registrations")
    assert registration.status == "waitlist"
    assert response.redirect_chain == [(my_registrations, 302)]
    notification = NotificationQueue.objects.get(recipient=member)
    assert notification.title == f"Waiting list: {event.title}"
    assert client.get(payment).url == my_registrations
    assert client.post(payment, {"provider": "bank_transfer"}).url == my_registrations
    registration.refresh_from_db()
    assert registration.payment_expires_at is None

    holder.delete()
    NotificationQueue.objects.all().delete()
    promote_from_waitlist(event)

    notification = NotificationQueue.objects.filter(recipient=member).first()
    assert notification.title == f"Spot available: {event.title}"
    assert "choose how to pay" in notification.body
    assert notification.url == payment
    assert client.get(payment).status_code == 200


def test_a_cancelled_registration_cannot_be_paid(
    client, events_area_page, payment_settings
):
    registration = EventRegistrationFactory(
        status="cancelled", payment_amount=50, payment_provider="bank_transfer"
    )
    client.force_login(registration.user)

    for page in ("payment_choice", "bank_transfer_instructions"):
        response = client.get(events_area_url(page, args=[registration.pk]))
        assert response.url == events_area_url("my_registrations")


def test_a_guest_hears_about_the_waiting_list_and_the_place(
    client, mailoutbox, django_capture_on_commit_callbacks
):
    event = EventPageFactory(max_attendees=2)
    holder = EventRegistrationFactory(event=event)

    with django_capture_on_commit_callbacks(execute=True):
        register(client, event, guests=1)

    [waiting] = mailoutbox
    assert waiting.subject == f"Waiting list: {event.title}"
    assert "has been confirmed" not in waiting.alternatives[0].content
    mailoutbox.clear()

    holder.delete()
    with override("de"):  # the language of who cancels
        promote_from_waitlist(event)

    [promoted] = mailoutbox
    assert promoted.to == ["maria@example.org"]
    assert promoted.subject == f"Registration confirmed: {event.title}"
    assert '<html lang="en">' in promoted.alternatives[0].content
