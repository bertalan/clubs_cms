"""A member who cancels a registration gets the same confirmation as a guest."""

import smtplib
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, override
from wagtail.models import Site

from apps.core.email_links import complete_address
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    EventsAreaPageFactory,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.notifications.tasks import process_notification_queue

pytestmark = pytest.mark.django_db

CANCELLED = "Your registration is cancelled."
PAID = (
    "Your registration is cancelled. You had already paid: the club knows it and decides about "
    "the refund."
)
NOT_YOU = "If you did not cancel it yourself, write to the club."


@pytest.fixture(autouse=True)
def area(payment_settings):
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()
    return EventsAreaPageFactory()


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride")


def member(**fields):
    return ClubUserFactory(
        **{
            "email": "w.member@example.org",
            "first_name": "Wilhelmina",
            "last_name": "Montgomery",
            "phone": "+39 333 9876543",
            **fields,
        }
    )


def registration_of(person, event, **fields):
    registration = EventRegistrationFactory(user=person, event=event, **fields)
    NotificationQueue.objects.all().delete()
    return registration


def cancel(client, registration):
    client.force_login(registration.user)
    response = client.post(events_area_url("cancel", args=[registration.pk]))
    registration.refresh_from_db()
    said = [str(message) for message in get_messages(response.wsgi_request)]
    client.get(response.url)  # the page shows them once
    return said


def words_of(email):
    return " ".join(email.body.split())


def test_the_member_gets_an_email(client, event, mailoutbox):
    registration = registration_of(member(), event, notes="Without gluten")

    said = cancel(client, registration)

    assert registration.status == "cancelled"
    (email,) = mailoutbox
    assert not NotificationQueue.objects.exists()
    text = words_of(email)
    assert email.to == ["w.member@example.org"]
    assert email.subject == "Registration cancelled: Winter ride"
    assert said == [CANCELLED]
    assert f"{CANCELLED} {NOT_YOU}" in text
    assert str(timezone.localtime(event.start_date).year) in text
    assert complete_address(events_area_url("my_registrations")) in text
    # The signed address is for who has no account.
    assert "/registration/" not in text
    for private in ("Wilhelmina", "Montgomery", "w.member@", "9876543", "gluten"):
        assert private not in text + email.alternatives[0][0]


def test_what_was_paid_is_said_like_on_the_page(client, event, mailoutbox):
    registration = registration_of(member(), event, payment_amount=50, payment_status="paid")

    said = cancel(client, registration)

    assert said == [PAID]
    assert PAID in words_of(mailoutbox[0])


def test_it_is_in_the_language_of_the_member(client, event, area, mailoutbox):
    translate(area, "de")
    registration = registration_of(member(email_language="de"), event)

    cancel(client, registration)

    with override("de"):
        subject = gettext("Registration cancelled: {event}").format(event="Winter ride")
        cancelled = gettext(CANCELLED)
        address = complete_address(events_area_url("my_registrations"))
    assert subject != "Registration cancelled: Winter ride"
    assert "/de/" in address
    assert mailoutbox[0].subject == subject
    assert cancelled in words_of(mailoutbox[0])
    assert address in mailoutbox[0].body


def test_without_a_choice_it_is_in_the_language_of_the_page(client, event, area, mailoutbox):
    translate(area, "de")
    registration = registration_of(member(), event)

    with override("de"):
        cancel(client, registration)
        subject = gettext("Registration cancelled: {event}").format(event="Winter ride")

    assert mailoutbox[0].subject == subject


def test_twice_is_once(client, event, mailoutbox):
    registration = registration_of(member(), event)

    cancel(client, registration)

    assert cancel(client, registration) == []
    assert len(mailoutbox) == 1


def test_a_refused_cancellation_sends_nothing(client, mailoutbox):
    started = EventPageFactory(
        start_date=timezone.now() - timedelta(hours=1),
        end_date=timezone.now() + timedelta(days=1),
    )
    registration = registration_of(member(), started)

    assert cancel(client, registration) == []

    assert registration.status == "registered"
    assert not mailoutbox


def test_when_the_staff_cancel_there_is_only_the_email_of_today(client, event, mailoutbox):
    registration = registration_of(member(digest_frequency="immediate"), event)
    secretary = ClubUserFactory(is_staff=True)
    secretary.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_eventregistration"])
    )
    client.force_login(secretary)
    fields = {
        name: value
        for name, value in model_to_dict(registration).items()
        if value is not None and value is not False
    }

    client.post(
        reverse("eventregistrations:edit", args=[registration.pk]),
        {**fields, "status": "cancelled"},
    )
    assert not mailoutbox
    process_notification_queue()

    registration.refresh_from_db()
    assert registration.status == "cancelled"
    (email,) = mailoutbox
    assert "The club has cancelled your registration" in email.body


@pytest.mark.parametrize(
    "choice",
    [{"email_notifications": False}, {"event_updates": False}, {"digest_frequency": "weekly"}],
)
def test_it_answers_what_the_member_did_and_is_no_news(client, event, mailoutbox, choice):
    """The account can be in the hands of somebody else: the choices about the news do not count."""
    cancel(client, registration_of(member(**choice), event))

    assert len(mailoutbox) == 1
    assert not NotificationQueue.objects.exists()


def test_a_member_without_an_address(client, event, mailoutbox):
    registration = registration_of(member(email=""), event)

    assert cancel(client, registration) == [CANCELLED]

    assert registration.status == "cancelled"
    assert not mailoutbox


def test_the_address_of_the_account_counts(client, event, mailoutbox):
    """Not one that a registration has kept from the time of the form."""
    registration = registration_of(member(), event, email="old@example.org")

    cancel(client, registration)

    assert mailoutbox[0].to == ["w.member@example.org"]


def test_nothing_leaves_a_demo_site(client, event, settings, monkeypatch):
    settings.DEMO_SITE = True
    settings.EMAIL_BACKEND = "apps.core.mail.DemoSiteBackend"
    monkeypatch.setattr(smtplib, "SMTP", None)  # not even a call to the server
    registration = registration_of(member(), event)

    assert cancel(client, registration) == [CANCELLED]
    assert registration.status == "cancelled"


def test_the_cancellation_stays_when_the_mail_server_does_not_answer(client, event, settings):
    settings.EMAIL_BACKEND = "nowhere.Backend"
    registration = registration_of(member(), event)

    assert cancel(client, registration) == [CANCELLED]
    assert registration.status == "cancelled"
