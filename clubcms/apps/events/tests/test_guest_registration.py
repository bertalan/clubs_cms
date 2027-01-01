"""A guest has no account: one page, with an address of its own, says everything."""

import re
import time
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.utils import timezone
from wagtail.models import PageViewRestriction, Site

from apps.events.models import EventRegistration
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.utils import promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
    translate,
)

pytestmark = pytest.mark.django_db

GUEST = {"first_name": "Wilhelmina", "last_name": "Guestson", "email": "w.guestson@example.org"}


@pytest.fixture(autouse=True)
def site_address():
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()


@pytest.fixture
def payment_settings(payment_settings):
    """A club that takes only bank transfers. See test_guest_payments.py for the others."""
    payment_settings.stripe_test_enabled = payment_settings.paypal_test_enabled = False
    payment_settings.save()
    return payment_settings


def register(client, event, **data):
    values = {
        **GUEST,
        **accepted_conditions(),
        "guests": 0,
        "website": "",
        "form_ts": int(time.time()) - 10,
        **data,
    }
    return client.post(event.url + "register/", values)


def confirmation(client, event, **data):
    """The page after the form, as somebody without the session of the guest opens it."""
    response = register(client, event, **data)
    assert response.status_code == 302
    return Client().get(response.url)


def text_of(response):
    main = BeautifulSoup(response.content, "html.parser").main
    return " ".join(main.get_text(" ").split())


def test_a_free_event(client, payment_settings):
    page = confirmation(client, EventPageFactory(title="Winter ride"))

    text = text_of(page)
    assert "Registration Confirmed" in text
    assert "Winter ride" in text
    assert "IBAN" not in text
    assert "€" not in text


def test_an_event_to_pay_shows_how_to_pay(client, payment_settings):
    event = EventPageFactory(title="Winter ride", base_fee=45)

    page = confirmation(client, event, guests=1)

    registration = EventRegistration.objects.get()
    assert registration.payment_provider == "bank_transfer"
    assert registration.payment_expires_at > timezone.now() + timedelta(days=4)
    text = text_of(page)
    assert "90.00 €" in text
    assert "IT60 X054 2811 1010 0000 0123 456" in text
    assert registration.payment_reference in text
    # Only a payment that has arrived confirms it.
    assert "Registration Confirmed" not in text


def test_a_demo_says_not_to_send_money(client, payment_settings, settings):
    url = register(client, EventPageFactory(base_fee=45)).url

    assert "do not send money" not in text_of(Client().get(url))
    settings.DEMO_SITE = True
    assert "do not send money" in text_of(Client().get(url))


def test_the_page_says_that_its_address_must_be_kept(client):
    """It is the only way back on a site that sends no emails."""
    assert "Keep the address of this page" in text_of(confirmation(client, EventPageFactory()))


def test_without_a_bank_transfer_the_guest_writes_to_the_club(client, payment_settings):
    """The site has no way to pay."""
    payment_settings.bank_transfer_enabled = False
    payment_settings.save()
    contact = ContactPageFactory()

    page = confirmation(client, EventPageFactory(base_fee=45))

    assert "45.00 €" in text_of(page)
    main = BeautifulSoup(page.content, "html.parser").main
    assert main.select_one(f'a[href="{contact.url}"]')
    assert EventRegistration.objects.get().payment_provider == ""


def test_the_day_before_it_is_too_late_for_a_transfer(client, payment_settings):
    event = EventPageFactory(base_fee=45, start_date=timezone.now() + timedelta(hours=20))

    page = confirmation(client, event)

    text = text_of(page)
    assert "45.00 €" in text
    assert "To pay, write to the club" in text
    assert "IBAN" not in text


def test_the_waiting_list(client, payment_settings):
    event = EventPageFactory(max_attendees=2, base_fee=45)
    EventRegistrationFactory(event=event)

    page = confirmation(client, event, guests=1)

    text = text_of(page)
    assert "you are on the waiting list" in text
    assert "IBAN" not in text
    assert EventRegistration.objects.get(user=None).payment_provider == ""


# ---------------------------------------------------------------------------
# Who can open it
# ---------------------------------------------------------------------------


def test_the_address_cannot_be_guessed(client):
    event = EventPageFactory()
    url = register(client, event).url
    registration = EventRegistration.objects.get()

    token = url.rstrip("/").rsplit("/", 1)[1]
    assert len(token) > 30
    for guess in (str(registration.pk), token[:-1], token[1:], token.swapcase()):
        assert Client().get(url.replace(token, guess)).status_code == 404


def test_the_page_has_no_personal_data(client):
    page = confirmation(client, EventPageFactory(), guest_names="Lucia Bianchi", notes="Vegan")

    assert page.status_code == 200
    for value in (*GUEST.values(), "Lucia Bianchi", "Vegan"):
        assert value not in page.text


def test_the_address_works_only_for_its_event(client):
    event, other = EventPageFactory(), EventPageFactory()
    url = register(client, event).url

    assert Client().get(url).status_code == 200
    assert Client().get(url.replace(event.url, other.url)).status_code == 404


def test_the_address_works_in_every_language(client):
    event = EventPageFactory()
    italian = translate(event, "it")
    url = register(client, event).url

    assert Client().get(url.replace(event.url, italian.url)).status_code == 200


def test_another_language_goes_on_when_one_is_offline(client, payment_settings):
    """The guest registered on a page that the club then took down, in that language only."""
    event = EventPageFactory(title="Winter ride", base_fee=45)
    italian = translate(event, "it")
    url = register(client, italian).url
    assert url.startswith(italian.url)

    italian.unpublish()

    page = Client().get(url)
    assert "45,00 €" in text_of(page)
    assert page.context["event"] == event
    # Only for who has the address.
    assert Client().get(italian.url).status_code == 404
    assert Client().get(italian.url + "register/").status_code == 404
    assert Client().get(url[:-5] + "xxxx/").status_code == 404

    event.unpublish()
    assert Client().get(url).status_code == 404


def test_the_other_language_keeps_its_privacy(client):
    event = EventPageFactory()
    italian = translate(event, "it")
    url = register(client, italian).url
    italian.unpublish()
    PageViewRestriction.objects.create(page=event, restriction_type=PageViewRestriction.LOGIN)

    response = Client().get(url)

    assert response.status_code == 302
    assert "login" in response.url


def test_a_member_registration_has_no_page_for_guests():
    registration = EventRegistrationFactory(user=ClubUserFactory())

    from apps.events.guests import guest_url

    assert Client().get(guest_url(registration)).status_code == 404


def test_no_copy_of_the_page_stays_around(client):
    page = confirmation(client, EventPageFactory())

    assert "no-store" in page["Cache-Control"]
    assert re.search(r'<meta name="robots" content="noindex', page.text)


# ---------------------------------------------------------------------------
# What happens later
# ---------------------------------------------------------------------------


def test_the_email_has_the_address_of_the_page(
    client, payment_settings, mailoutbox, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        url = register(client, EventPageFactory(base_fee=45)).url

    [email] = mailoutbox
    registration = EventRegistration.objects.get()
    for text in (email.body, email.alternatives[0][0]):
        assert f"http://testserver{url}" in text
        assert registration.payment_reference in text


def email_after_registering(client, capture, event):
    with capture(execute=True):
        register(client, event)
    from django.core import mail

    [email] = mail.outbox
    return email.subject, [email.body, email.alternatives[0][0]]


@pytest.mark.parametrize("transfers", [True, False])
def test_the_email_confirms_nothing_before_the_payment(
    client, payment_settings, django_capture_on_commit_callbacks, transfers
):
    payment_settings.bank_transfer_enabled = transfers
    payment_settings.save()
    event = EventPageFactory(title="Winter ride", base_fee=45)

    subject, texts = email_after_registering(client, django_capture_on_commit_callbacks, event)

    assert subject == "Registration received: Winter ride"
    for text in texts:
        assert "Registration received" in text
        assert "Your place is booked. The club confirms it when the payment arrives." in text
        assert "confirmed" not in text.lower() and "confirmation" not in text.lower()


def test_the_email_confirms_a_registration_with_nothing_to_pay(
    client, payment_settings, django_capture_on_commit_callbacks
):
    event = EventPageFactory(title="Winter ride")

    subject, texts = email_after_registering(client, django_capture_on_commit_callbacks, event)

    assert subject == "Registration confirmed: Winter ride"
    for text in texts:
        assert "has been confirmed" in text
        assert "payment arrives" not in text


def test_a_place_that_becomes_free_comes_with_how_to_pay(client, payment_settings, mailoutbox):
    event = EventPageFactory(max_attendees=1, base_fee=45)
    taken = EventRegistrationFactory(event=event)
    # The form is open only while there is a place: somebody took it in the meantime.
    waiting = EventRegistrationFactory(
        event=event, user=None, email=GUEST["email"], status="waitlist", payment_amount=45
    )
    mailoutbox.clear()
    taken.status = "cancelled"
    taken.save()

    promote_from_waitlist(event)

    waiting.refresh_from_db()
    assert waiting.payment_provider == "bank_transfer"
    [address] = re.findall(r"http://testserver(\S+/registration/[^\s<]+)", mailoutbox[-1].body)
    assert "IT60 X054 2811 1010 0000 0123 456" in text_of(Client().get(address))


def test_a_late_transfer_and_a_cancelled_registration(client, payment_settings):
    url = register(client, EventPageFactory(base_fee=45)).url
    EventRegistration.objects.update(payment_expires_at=timezone.now() - timedelta(hours=1))

    expire_pending_bank_transfers()
    assert "IBAN" in text_of(Client().get(url))

    EventRegistration.objects.update(status="cancelled")
    text = text_of(Client().get(url))
    assert "Registration cancelled" in text
    assert "IBAN" not in text


def test_a_paid_registration(client, payment_settings):
    url = register(client, EventPageFactory(base_fee=45)).url
    EventRegistration.objects.update(payment_status="paid")

    text = text_of(Client().get(url))
    assert "Registration Confirmed" in text
    assert "IBAN" not in text
