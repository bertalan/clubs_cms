"""
The person hears that the payment has arrived, whoever writes it down.

Only if the place is sure. In the other cases staff decide, and nothing is promised.
"""

import json
import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Permission
from django.db import connection
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import override
from wagtail.models import Site

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import record_payment, tell_payment_arrived
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.notifications.services import pause_notifications

pytestmark = pytest.mark.django_db

REFERENCE = "EVT-00001-ABCD"


@pytest.fixture(autouse=True)
def site(events_area_page, payment_settings):
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()


@pytest.fixture(autouse=True)
def treasurer(client):
    user = ClubUserFactory(username="treasurer", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_eventregistration"])
    )
    client.force_login(user)
    return user


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride", base_fee=50)


def unpaid(event, **fields):
    values = {
        "payment_provider": "bank_transfer",
        "payment_amount": 50,
        "payment_expires_at": timezone.now() + timedelta(days=3),
        **fields,
    }
    registration = EventRegistrationFactory(event=event, **values)
    NotificationQueue.objects.all().delete()
    return registration


def guest(event, **fields):
    return unpaid(event, user=None, email="guest@example.org", **fields)


# ---------------------------------------------------------------------------
# The ways a payment is written down
# ---------------------------------------------------------------------------


def with_stripe(client, registration, page=1, cents=5000):
    metadata = {"registration_id": str(registration.pk), "event_id": str(registration.event_id)}
    session = {
        "id": f"cs_{registration.pk}_{page}",
        "payment_intent": f"pi_{registration.pk}_{page}",
        "amount_total": cents,
        "metadata": metadata,
    }
    event = stripe.StripeObject.construct_from(
        {"type": "checkout.session.completed", "data": {"object": session}}, "sk_test_xxx"
    )
    with patch("apps.events.views.stripe_lib.Webhook.construct_event", return_value=event):
        response = client.post(
            reverse("events:stripe_webhook"), json.dumps({}), content_type="application/json"
        )
    assert response.status_code == 200


def with_paypal(client, registration):
    record_payment(
        "paypal",
        f"order_{registration.pk}",
        f"capture_{registration.pk}",
        registration_pk=registration.pk,
        amount=registration.payment_amount,
    )


def transfer_received(client, registration):
    url = reverse("events_transfer_decision", args=[registration.pk])
    assert client.post(url, {"decision": "received"}).status_code == 302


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


def in_the_form(client, registration):
    edit(client, registration, payment_status="paid")


ALL_WAYS = [with_stripe, with_paypal, transfer_received, in_the_form]
WAYS = pytest.mark.parametrize("pay", ALL_WAYS)


@pytest.fixture()
def paid(client, django_capture_on_commit_callbacks):
    def run(pay, registration, **options):
        with django_capture_on_commit_callbacks(execute=True):
            pay(client, registration, **options)
        return EventRegistration.objects.get(pk=registration.pk)

    return run


def notices(registration):
    return NotificationQueue.objects.filter(recipient=registration.user)


def day_of(event):
    return date_format(timezone.localtime(event.start_date), "DATETIME_FORMAT")


def words(text):
    return " ".join(text.split())


def texts_of(mail):
    html = re.sub(r"<[^>]+>", "", mail.alternatives[0].content)
    return [words(mail.body), words(html)]


# ---------------------------------------------------------------------------
# What the person reads
# ---------------------------------------------------------------------------


@WAYS
def test_a_member_hears_that_the_payment_arrived(paid, event, pay):
    registration = unpaid(event)

    assert paid(pay, registration).payment_status == "paid"

    notice = notices(registration).get()
    assert (notice.notification_type, notice.channel) == ("payment_confirmed", "email")
    assert notice.title == "Payment received: Winter ride"
    assert notice.body.startswith(
        "We have received your payment of 50.00 € for Winter ride. "
        f"Your place on {day_of(event)} is confirmed.\n"
    )
    assert notice.url == event.url


@WAYS
def test_a_guest_hears_too(paid, event, pay, mailoutbox):
    registration = guest(event)

    paid(pay, registration)

    [mail] = mailoutbox
    assert mail.to == ["guest@example.org"]
    assert mail.subject == "Payment received: Winter ride"
    assert f"http://testserver{event.url}registration/{registration.pk}/" in mail.body
    for text in texts_of(mail):
        assert "We have received your payment of 50.00 € for Winter ride." in text
        assert f"Your place on {day_of(event)} is confirmed." in text
        assert "Registration Confirmed" not in text
        assert "Payment Reference" not in text
        assert "how to pay" not in text


def test_the_plain_text_of_a_guest_has_no_html_codes(event, mailoutbox):
    event.title = "Rosa's ride & lunch"
    event.save()

    tell_payment_arrived(guest(event, payment_status="paid"))

    [mail] = mailoutbox
    assert "Rosa's ride & lunch" in mail.body
    assert not re.search(r"&#?\w+;", mail.body)
    [(html, _)] = mail.alternatives
    assert "Rosa&#x27;s ride &amp; lunch" in html


@WAYS
def test_the_reference_is_there_if_the_transfer_has_one(paid, event, pay, mailoutbox):
    """Who pays by card can have asked for a transfer before: the reference is not of the card."""
    member = unpaid(event, payment_reference=REFERENCE)
    visitor = guest(event, payment_reference=REFERENCE)

    paid(pay, member)
    paid(pay, visitor)

    by_transfer = pay in (transfer_received, in_the_form)
    line = f"\nPayment reference: {REFERENCE}\n"
    assert (line in notices(member).get().body) == by_transfer
    [mail] = mailoutbox
    for text in texts_of(mail):
        assert (f"Payment reference {REFERENCE}" in text) == by_transfer
        assert (REFERENCE in text) == by_transfer


@WAYS
@pytest.mark.parametrize(
    "language, title, amount",
    [
        ("it", "Pagamento ricevuto: Winter ride", "50,00 €"),
        ("de", "Zahlung eingegangen: Winter ride", "50,00 €"),
    ],
)
def test_the_message_has_the_language_of_the_person(
    paid, event, pay, mailoutbox, settings, language, title, amount
):
    """Not the one of the provider or of the staff who write the payment down."""
    settings.MEMBER_EMAIL_LANGUAGE = language
    member = unpaid(event)
    visitor = guest(translate(event, language))

    paid(pay, member)
    paid(pay, visitor)

    with override(language):
        day = day_of(event)
    notice = notices(member).get()
    [mail] = mailoutbox
    assert (notice.title, mail.subject) == (title, title)
    assert f'<html lang="{language}">' in mail.alternatives[0].content
    for text in [notice.body, *texts_of(mail)]:
        assert amount in text
        assert day in text
        assert "payment" not in text and "confirmed" not in text


def test_the_amount_is_the_money_that_arrived(paid, event):
    """Staff can change the amount while the page of Stripe is open."""
    registration = unpaid(event, payment_amount=40)

    paid(with_stripe, registration, cents=5000)

    body = notices(registration).get().body
    assert "50.00 €" in body
    assert "40.00" not in body


@WAYS
def test_the_message_names_nobody(paid, event, pay, mailoutbox):
    people = {
        "guests": 1,
        "guest_names": "Wilhelmina Guestson",
        "notes": "Allergic to nuts",
        "has_passenger": True,
        "passenger_first_name": "Bartholomew",
        "passenger_last_name": "Pillion",
        "passenger_email": "pillion@example.org",
        "passenger_phone": "+39 340 7654321",
        "passenger_emergency_contact": "Philippa",
    }
    member = unpaid(event, **people)
    visitor = guest(event, first_name="Ottoline", last_name="Visitor", **people)

    paid(pay, member)
    paid(pay, visitor)

    [mail] = mailoutbox
    texts = [notices(member).get().body, mail.body, mail.alternatives[0].content]
    private = [value for value in people.values() if isinstance(value, str)]
    for text in texts:
        for name in [*private, "Ottoline", "guest@example.org"]:
            assert name not in text


# ---------------------------------------------------------------------------
# Once, and only if it is true
# ---------------------------------------------------------------------------


def silence(mailoutbox):
    return not NotificationQueue.objects.exclude(
        notification_type="staff_task"
    ).exists() and not mailoutbox


@WAYS
@pytest.mark.parametrize("again", ALL_WAYS)
def test_nobody_hears_twice(paid, event, pay, again, mailoutbox):
    for registration in [unpaid(event), guest(event)]:
        paid(pay, registration)
        paid(again, paid(again, registration))

    assert NotificationQueue.objects.filter(notification_type="payment_confirmed").count() == 1
    assert len(mailoutbox) == 1


def test_a_second_payment_promises_nothing(paid, event, mailoutbox):
    registration = unpaid(event)
    paid(with_stripe, registration)
    notices(registration).delete()

    paid(with_stripe, registration, page=2)

    assert LatePayment.objects.get().reason == "paid"
    assert silence(mailoutbox)


@WAYS
@pytest.mark.parametrize("status", ["cancelled", "waitlist"])
def test_without_a_place_there_is_nothing_to_confirm(paid, event, pay, status, mailoutbox):
    paid(pay, unpaid(event, status=status))
    paid(pay, guest(event, status=status))

    assert silence(mailoutbox)


@WAYS
def test_an_event_that_is_no_longer_online_is_not_confirmed(paid, event, pay, mailoutbox):
    registrations = [unpaid(event), guest(event)]
    event.unpublish()

    for registration in registrations:
        assert paid(pay, registration).payment_status == "paid"

    assert silence(mailoutbox)


@WAYS
def test_nobody_hears_about_an_event_that_is_over(paid, pay, mailoutbox):
    event = EventPageFactory(start_date=timezone.now() - timedelta(days=2))

    for registration in [unpaid(event), guest(event)]:
        assert paid(pay, registration).payment_status == "paid"

    assert silence(mailoutbox)


@WAYS
def test_nobody_hears_while_the_notifications_are_paused(paid, event, pay, mailoutbox):
    registrations = [unpaid(event), guest(event)]

    with pause_notifications():
        for registration in registrations:
            assert paid(pay, registration).payment_status == "paid"

    assert silence(mailoutbox)


@pytest.mark.parametrize("price", [{"payment_amount": 0}, {}])
def test_who_paid_nothing_gets_no_thanks_for_a_payment(client, event, price, mailoutbox):
    """Staff can also give the place for free and leave the price where it was."""
    for registration in [unpaid(event), guest(event)]:
        edit(client, registration, payment_status="paid", payment_provider="free", **price)
        registration.refresh_from_db()
        assert registration.payment_status == "paid"

    assert silence(mailoutbox)


def test_other_changes_of_staff_do_not_repeat_the_message(client, event, mailoutbox):
    for registration in [unpaid(event), guest(event)]:
        edit(client, registration, payment_status="refunded")
        edit(client, registration, payment_status="pending", guests=1)

    assert silence(mailoutbox)


# ---------------------------------------------------------------------------
# The payment comes first
# ---------------------------------------------------------------------------


@WAYS
def test_the_message_waits_for_the_commit(paid, event, pay):
    """Nobody waits for a mail server with the registration locked."""
    open_transactions = []

    def look(*args, **kwargs):
        open_transactions.append(list(connection.savepoint_ids))

    with (
        patch("apps.notifications.services.create_notification", look),
        patch("django.core.mail.EmailMultiAlternatives.send", look),
    ):
        paid(pay, unpaid(event))
        paid(pay, guest(event))

    assert [found for found in open_transactions if found] == []
    assert len(open_transactions) >= 2


@WAYS
def test_a_message_that_fails_stops_nothing(paid, event, pay, caplog, settings):
    registrations = [unpaid(event), guest(event)]
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"

    with (
        patch("apps.notifications.services.create_notification", side_effect=RuntimeError),
        patch("smtplib.SMTP", side_effect=ConnectionRefusedError),
    ):
        for registration in registrations:
            assert paid(pay, registration).payment_status == "paid"

    failures = [record for record in caplog.records if record.exc_info]
    assert len(failures) == 2
    for registration, record in zip(registrations, failures, strict=True):
        assert f"registration {registration.pk}" in record.getMessage()


def test_the_success_page_after_the_webhook_repeats_nothing(
    client, paid, event, events_area_page, django_capture_on_commit_callbacks
):
    registration = unpaid(event, payment_provider="stripe", payment_session_id="cs_1")
    client.force_login(registration.user)
    session = stripe.StripeObject.construct_from(
        {
            "id": "cs_1",
            "payment_status": "paid",
            "payment_intent": "pi_1",
            "amount_total": 5000,
            "metadata": {
                "registration_id": str(registration.pk),
                "event_id": str(registration.event_id),
            },
        },
        "sk_test_xxx",
    )
    success = events_area_page.url + events_area_page.reverse_subpage(
        "payment_success", args=[registration.pk]
    )

    with (
        patch("stripe.checkout.Session.retrieve", return_value=session),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert client.get(success).status_code == 200
    paid(with_stripe, registration)
    assert client.get(success).status_code == 200

    assert notices(registration).get().title == "Payment received: Winter ride"
    assert registration.payment_amount == Decimal(50)
