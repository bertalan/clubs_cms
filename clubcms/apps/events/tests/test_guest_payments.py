"""A guest pays by card, with PayPal or by bank transfer, from the signed page of the registration."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.utils import timezone
from wagtail.models import Site

from apps.events.guests import guest_url
from apps.events.models import EventRegistration, LatePayment
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.utils import promote_from_waitlist
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory

pytestmark = pytest.mark.django_db

EMAIL = "w.guestson@example.org"


@pytest.fixture(autouse=True)
def shop(payment_settings):
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()
    return payment_settings


@pytest.fixture()
def registration(mailoutbox):
    registration = EventRegistrationFactory(
        event=EventPageFactory(title="Winter ride", base_fee=50),
        user=None,
        first_name="Wilhelmina",
        email=EMAIL,
        payment_amount=50,
        payment_expires_at=timezone.now() + timedelta(days=5),
    )
    mailoutbox.clear()
    return registration


@pytest.fixture()
def stripe_session():
    """What Stripe says about the session, and the last request to open one."""
    session = SimpleNamespace(
        id="cs_1",
        url="https://stripe.test/pay",
        payment_status="unpaid",
        payment_intent="pi_1",
        amount_total=5000,
        metadata=None,
    )
    with (
        patch("stripe.checkout.Session.create", return_value=session) as create,
        patch("stripe.checkout.Session.retrieve", return_value=session),
    ):
        session.create = create
        yield session


def main_of(response):
    return BeautifulSoup(response.content, "html.parser").main


def text_of(response):
    return " ".join(main_of(response).get_text(" ").split())


def choices(response):
    return [button["value"] for button in main_of(response).select("button[name=provider]")]


def choose(registration, provider, **options):
    return Client(**options).post(guest_url(registration), {"provider": provider})


def paid(registration):
    registration.refresh_from_db()
    return registration.payment_status == "paid"


# ---------------------------------------------------------------------------
# The choice
# ---------------------------------------------------------------------------


def test_the_page_offers_every_way_to_pay(registration):
    response = Client().get(guest_url(registration))

    assert choices(response) == ["stripe", "paypal", "bank_transfer"]
    assert "Deadline" in text_of(response)
    assert "IBAN" not in text_of(response)


def test_registering_opens_the_choice(client):
    """With only one way to pay there is nothing to choose: see test_guest_registration.py."""
    event = EventPageFactory(base_fee=50)
    form = {"first_name": "W", "last_name": "G", "email": EMAIL, "guests": 1, "form_ts": 1}

    response = client.post(event.url + "register/", form, follow=True)

    registration = EventRegistration.objects.get()
    assert registration.payment_provider == ""
    assert registration.payment_expires_at
    assert registration.payment_amount == 100
    assert choices(response) == ["stripe", "paypal", "bank_transfer"]


def test_who_gets_a_place_can_choose(mailoutbox):
    event = EventPageFactory(base_fee=50, max_attendees=1)
    waiting = EventRegistrationFactory(
        event=event, user=None, email=EMAIL, status="waitlist", payment_amount=50
    )

    promote_from_waitlist(event)

    waiting.refresh_from_db()
    assert waiting.payment_provider == ""
    assert guest_url(waiting) in mailoutbox[-1].body
    assert "stripe" in choices(Client().get(guest_url(waiting)))


def test_only_a_way_that_the_club_offers(shop, registration, stripe_session):
    shop.stripe_test_enabled = False
    shop.save()

    assert choices(Client().get(guest_url(registration))) == ["paypal", "bank_transfer"]
    for provider in ("stripe", "cash", ""):
        assert "temporarily unavailable" in text_of(choose(registration, provider))
    stripe_session.create.assert_not_called()


@pytest.mark.parametrize("status, payment", [("waitlist", "pending"), ("cancelled", "pending"), ("confirmed", "paid")])
def test_nothing_to_pay_nothing_to_choose(registration, stripe_session, status, payment):
    EventRegistration.objects.update(status=status, payment_status=payment)

    assert choices(Client().get(guest_url(registration))) == []
    assert choose(registration, "stripe").url == guest_url(registration)
    stripe_session.create.assert_not_called()


def test_a_service_that_does_not_answer(registration, stripe_session):
    stripe_session.create.side_effect = RuntimeError("no network")

    response = choose(registration, "stripe")

    assert main_of(response).select_one("[role=alert]")
    assert "Payment service temporarily unavailable" in text_of(response)
    assert "stripe" in choices(response)


# ---------------------------------------------------------------------------
# Whose registration it is
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("page", ["guest_registration", "guest_paypal_return"])
def test_nobody_pays_with_the_address_of_somebody_else(registration, page, paypal, stripe_session):
    other = EventRegistrationFactory(event=registration.event, user=None, payment_amount=50)
    member = EventRegistrationFactory(event=registration.event, payment_amount=50)
    EventRegistration.objects.update(payment_provider="paypal", payment_session_id="ORDER-1")
    address = guest_url(registration, page=page)
    signature = guest_url(registration).rstrip("/").rsplit("/", 1)[1]
    elsewhere = EventPageFactory()

    wrong = [
        address.replace(f"/{registration.pk}/", f"/{other.pk}/"),
        address.replace(signature, signature.swapcase()),
        address.replace(registration.event.url, elsewhere.url),
        guest_url(member, page=page),  # a good signature, but members sign in
    ]
    for client in (Client(), Client()):
        for url in wrong:
            assert client.get(url).status_code == 404
            assert client.post(url, {"provider": "stripe"}).status_code == 404
        client.force_login(ClubUserFactory())

    stripe_session.create.assert_not_called()
    assert paypal.asked == []


def test_a_guest_cannot_use_the_pages_of_the_members(registration, events_area_page):
    for page in ("", "success/", "cancel/", "bank-transfer/"):
        url = f"{events_area_page.url}payment/{registration.pk}/{page}"
        assert "login" in Client().get(url).url
        member = Client()
        member.force_login(ClubUserFactory())
        assert member.get(url).status_code == 404


def test_the_choice_needs_the_token_of_the_form(registration, stripe_session):
    assert choose(registration, "stripe", enforce_csrf_checks=True).status_code == 403
    assert main_of(Client().get(guest_url(registration))).select_one(
        "form input[name=csrfmiddlewaretoken]"
    )
    stripe_session.create.assert_not_called()


# ---------------------------------------------------------------------------
# By card
# ---------------------------------------------------------------------------


def test_a_guest_pays_by_card(registration, stripe_session, mailoutbox, django_capture_on_commit_callbacks):
    assert choose(registration, "stripe").url == "https://stripe.test/pay"

    asked = stripe_session.create.call_args.kwargs
    page = "http://testserver" + guest_url(registration)
    assert asked["success_url"] == page + "?session_id={CHECKOUT_SESSION_ID}"
    assert asked["cancel_url"] == page + "?unpaid=1"
    assert EMAIL not in str(asked) and "Wilhelmina" not in str(asked)

    # Faster than the webhook, and Stripe does not know yet
    response = Client().get(guest_url(registration) + "?session_id=cs_1")
    assert "is being processed" in text_of(response)
    assert choices(response) == []
    assert not paid(registration)

    stripe_session.payment_status = "paid"
    with django_capture_on_commit_callbacks(execute=True):
        response = Client().get(guest_url(registration) + "?session_id=cs_1")
    assert response.url == guest_url(registration)
    assert paid(registration)
    text = text_of(Client().get(response.url))
    assert "Registration Confirmed" in text
    assert "Your payment has been received." in text
    assert mailoutbox[-1].subject == "Payment received: Winter ride"


def test_an_invented_session_pays_nothing(registration, stripe_session):
    """Only the session that the site opened for this registration counts."""
    stripe_session.payment_status = "paid"
    Client().get(guest_url(registration) + "?session_id=cs_of_somebody_else")
    assert not paid(registration)


def test_who_gives_up_can_choose_again(registration):
    response = Client().get(guest_url(registration) + "?unpaid=1")

    assert "Your payment was not completed." in text_of(response)
    assert len(choices(response)) == 3


# ---------------------------------------------------------------------------
# With PayPal
# ---------------------------------------------------------------------------


@pytest.fixture()
def approved(registration, paypal):
    """The guest has approved the order. Returns the address where PayPal sends the guest."""
    assert choose(registration, "paypal").url == "https://paypal.test/approve"
    [order] = paypal.orders
    context = order["payment_source"]["paypal"]["experience_context"]
    assert context["cancel_url"] == f"http://testserver{guest_url(registration)}?unpaid=1"
    assert EMAIL not in str(order)
    return context["return_url"].removeprefix("http://testserver")


def test_a_guest_pays_with_paypal(registration, paypal, approved):
    paypal.capture = "COMPLETED"

    assert Client().get(approved).url == guest_url(registration)
    assert paid(registration)

    # The page is opened again: the money does not move twice
    assert Client().get(approved).url == guest_url(registration)
    assert paypal.asked == ["capture"]


def test_paypal_says_no(registration, paypal, approved):
    paypal.capture, paypal.order = 422, "APPROVED"

    assert Client().get(approved).url == guest_url(registration) + "?unpaid=1"
    assert not paid(registration)
    assert not LatePayment.objects.exists()


def test_paypal_does_not_answer(registration, paypal, approved, stripe_session, mailoutbox):
    response = Client().get(approved, follow=True)

    assert "please do not pay again" in text_of(response)
    assert choices(response) == []
    assert choose(registration, "stripe").url == guest_url(registration)
    stripe_session.create.assert_not_called()

    # Later PayPal says that nothing was paid: the guest hears it and can choose again.
    mailoutbox.clear()
    paypal.capture, paypal.order = 422, "APPROVED"
    expire_pending_bank_transfers()
    [email] = mailoutbox
    assert (email.to, email.subject) == ([EMAIL], "Payment not received: Winter ride")
    for text in (email.body, email.alternatives[0][0]):
        assert "you have paid nothing" in text
        assert guest_url(registration) in text
    assert len(choices(Client().get(guest_url(registration)))) == 3


def test_paypal_after_the_registration_is_cancelled(registration, paypal, approved):
    EventRegistration.objects.update(status="cancelled")
    paypal.capture = "COMPLETED"

    Client().get(approved)

    assert paypal.asked == []
    assert not paid(registration)


# ---------------------------------------------------------------------------
# By bank transfer
# ---------------------------------------------------------------------------


def test_a_guest_chooses_the_bank_transfer(registration, mailoutbox):
    for _time in range(2):
        response = choose(registration, "bank_transfer")
        assert response.url == guest_url(registration)

    registration.refresh_from_db()
    response = Client().get(guest_url(registration))
    assert registration.payment_reference in text_of(response)
    assert "IT60 X054 2811 1010 0000 0123 456" in text_of(response)
    # Still free to pay in another way
    assert choices(response) == ["stripe", "paypal"]
    # The reference arrives by email, once
    [email] = mailoutbox
    assert registration.payment_reference in email.body


def test_the_deadline_of_a_late_transfer_does_not_move(registration):
    choose(registration, "bank_transfer")
    passed = timezone.now() - timedelta(hours=1)
    EventRegistration.objects.update(payment_expires_at=passed, payment_status="expired")

    choose(registration, "bank_transfer")

    registration.refresh_from_db()
    assert registration.payment_expires_at == passed
    assert registration.is_overdue


def test_too_late_for_a_transfer(registration):
    type(registration.event).objects.update(start_date=timezone.now() + timedelta(hours=20))

    response = Client().get(guest_url(registration))

    assert choices(response) == ["stripe", "paypal"]
    assert "It is too late for a bank transfer" in text_of(response)
    assert "temporarily unavailable" in text_of(choose(registration, "bank_transfer"))


# ---------------------------------------------------------------------------
# A payment without a place
# ---------------------------------------------------------------------------


def test_the_money_arrives_when_the_place_is_gone(registration, stripe_session):
    choose(registration, "stripe")
    EventRegistration.objects.update(status="cancelled")
    stripe_session.payment_status = "paid"

    response = Client().get(guest_url(registration) + "?session_id=cs_1", follow=True)

    assert "Your payment has arrived, but your registration is cancelled" in text_of(response)
    assert LatePayment.objects.get().reason == "no_place"
