"""A guest cancels from the signed page of the registration, with the rules of the members."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.utils import timezone
from wagtail.models import Site

from apps.events.guests import guest_url
from apps.events.models import LatePayment
from apps.factories import EventPageFactory, EventRegistrationFactory, translate

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(payment_settings):
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()


def guest_of(event, **fields):
    return EventRegistrationFactory(
        event=event, user=None, first_name="Wilhelmina", email="w.guestson@example.org", **fields
    )


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride")


def cancel_address(registration):
    return guest_url(registration, page="guest_cancel")


def main_of(response):
    return BeautifulSoup(response.content, "html.parser").main


def text_of(response):
    return " ".join(main_of(response).get_text(" ").split())


def status_of(registration):
    registration.refresh_from_db()
    return registration.status


def test_the_guest_cancels_after_a_question(event):
    registration = guest_of(event)
    page = Client().get(guest_url(registration))
    link = main_of(page).select_one(f'a[href="{cancel_address(registration)}"]')
    assert link.get_text(strip=True) == "Cancel the registration"

    question = Client().get(link["href"])

    # Mail programs open the addresses by themselves.
    assert status_of(registration) == "registered"
    assert "Winter ride" in text_of(question)
    form = main_of(question).select_one("form[method=post]")
    assert form.select_one("[name=csrfmiddlewaretoken]")
    assert main_of(question).select_one(f'a[href="{guest_url(registration)}"]')

    answer = Client().post(link["href"], follow=True)

    assert status_of(registration) == "cancelled"
    assert answer.redirect_chain == [(guest_url(registration), 302)]
    assert "Your registration is cancelled." in answer.text
    assert "The club has cancelled" not in answer.text
    assert cancel_address(registration) not in answer.text


def test_it_needs_the_token_of_the_form(event):
    registration = guest_of(event)

    answer = Client(enforce_csrf_checks=True).post(cancel_address(registration))

    assert answer.status_code == 403
    assert status_of(registration) == "registered"


@pytest.mark.parametrize("method", ["get", "post"])
def test_only_who_has_the_address_cancels(event, method):
    mine, other = guest_of(event), guest_of(event)
    signature = cancel_address(mine).rstrip("/").split("/")[-2]
    forged = cancel_address(other).replace(
        cancel_address(other).rstrip("/").split("/")[-2], signature
    )

    assert getattr(Client(), method)(forged).status_code == 404
    assert status_of(other) == "registered"


def test_the_address_of_a_member_registration_cancels_nothing(event):
    registration = EventRegistrationFactory(event=event)

    assert Client().post(cancel_address(registration)).status_code == 404
    assert status_of(registration) == "registered"


@pytest.mark.parametrize("starts_in, allowed", [(1, True), (-1, False)])
def test_until_the_event_starts(starts_in, allowed):
    event = EventPageFactory(
        start_date=timezone.now() + timedelta(hours=starts_in),
        end_date=timezone.now() + timedelta(days=2),
    )
    registration = guest_of(event)
    address = cancel_address(registration)

    assert (address in Client().get(guest_url(registration)).text) == allowed
    assert Client().get(address).status_code == (200 if allowed else 302)
    Client().post(address)

    assert (status_of(registration) == "cancelled") == allowed


def test_what_was_paid_goes_to_the_staff(event):
    registration = guest_of(event, payment_amount=50, payment_status="paid")

    question = Client().get(cancel_address(registration))
    assert "The club decides if it gives the money back." in text_of(question)
    answer = Client().post(cancel_address(registration), follow=True)

    assert status_of(registration) == "cancelled"
    assert registration.payment_status == "paid"
    assert LatePayment.objects.get().reason == "cancelled"
    assert "the club knows it and decides about the refund" in answer.text


def test_who_has_sent_a_transfer_is_told_to_write(event):
    registration = guest_of(
        event,
        payment_amount=50,
        payment_provider="bank_transfer",
        payment_reference="CLUB-1",
        payment_expires_at=timezone.now() + timedelta(days=3),
    )

    question = text_of(Client().get(cancel_address(registration)))

    assert "If your bank transfer has already left, write to the club" in question


def test_the_place_goes_to_who_is_waiting():
    event = EventPageFactory(max_attendees=1)
    registration = guest_of(event)
    waiting = EventRegistrationFactory(event=event, status="waitlist")

    Client().post(cancel_address(registration))

    assert status_of(waiting) == "registered"


def test_twice_is_once(event, mailoutbox):
    registration = guest_of(event, payment_amount=50, payment_status="paid")
    address = cancel_address(registration)
    Client().post(address)
    mailoutbox.clear()

    answer = Client().post(address, follow=True)

    assert answer.status_code == 200
    assert LatePayment.objects.count() == 1
    assert not mailoutbox


def test_the_guest_gets_an_email(event, mailoutbox):
    """Who has the address can cancel, and it can be in the hands of somebody else."""
    registration = guest_of(event)
    mailoutbox.clear()

    Client().post(cancel_address(registration))

    (email,) = mailoutbox
    assert email.to == [registration.email]
    assert email.subject == "Registration cancelled: Winter ride"
    assert "Your registration is cancelled." in email.body
    assert "If you did not cancel it yourself, write to the club." in email.body
    assert "The club has cancelled" not in email.body


def test_the_email_of_the_registration_says_how(event, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        guest_of(event)

    assert "you can cancel your registration on the same page" in mailoutbox[0].body


def test_the_club_did_it_and_the_page_does_not_say_who(event):
    registration = guest_of(event, status="cancelled")

    text = text_of(Client().get(guest_url(registration)))

    assert "Your registration for Winter ride is cancelled." in text
    assert "If you did not expect this, please contact the club." in text


def test_the_page_answers_below_another_language(event):
    italian = translate(event, "it")
    registration = guest_of(italian)
    address = cancel_address(registration)
    italian.unpublish()

    assert Client().get(address).status_code == 200
    Client().post(address)

    assert status_of(registration) == "cancelled"


def test_nobody_keeps_a_copy_of_the_page(event):
    response = Client().get(cancel_address(guest_of(event)))

    assert "no-store" in response["Cache-Control"]
    assert 'name="robots" content="noindex' in response.text
