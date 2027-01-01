"""
Who does not pay in time loses the registration, and the site does it by itself.

Not who chose a bank transfer, which can be on its way: see test_overdue_transfers.py.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
import stripe
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.events import cancellations
from apps.events.guests import guest_url
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import record_payment, settle_paypal_order
from apps.events.tasks import close_unpaid, expire_pending_bank_transfers
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
)
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
CARD = {"payment_provider": "stripe", "payment_session_id": "cs_1"}
PAYPAL = {"payment_provider": "paypal", "payment_session_id": "ORDER-1"}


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
    return EventPageFactory(title="Winter ride", max_attendees=1, base_fee=50)


@pytest.fixture()
def waiting(event):
    return EventRegistrationFactory(event=event, status="waitlist", payment_amount=50)


@pytest.fixture()
def expire(stripe_session):
    """Stripe closes the page when the site asks, unless a test says otherwise."""
    with patch("stripe.checkout.Session.expire") as expire:
        yield expire


def unpaid(event, late=2 * HOUR, **fields):
    """The person was told the deadline, unless ``told_expires_at`` says otherwise."""
    values = {"payment_amount": 50, "payment_expires_at": timezone.now() - late, **fields}
    told = values.pop("told_expires_at", values["payment_expires_at"])
    registration = EventRegistrationFactory(event=event, **values)
    NotificationQueue.objects.filter(channel="email").delete()
    has_heard(registration, told)
    return registration


def has_heard(registration, deadline):
    """The message with this deadline has left. Nobody was told if it is None."""
    registration.told_expires_at, registration.told_with = deadline, None
    if deadline and registration.user:
        # Not an email, so that mail_to() finds only the next ones.
        registration.told_with = NotificationQueue.objects.create(
            recipient=registration.user, channel="push", status="sent", sent_at=timezone.now()
        )
    registration.save(update_fields=["told_expires_at", "told_with"])


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def state(registration):
    registration = stored(registration)
    return registration.status, registration.payment_status


def is_closed(registration):
    registration = stored(registration)
    closed = registration.status == "cancelled"
    assert closed == bool(registration.closed_by_site_at)
    return closed


def mail_to(user):
    return NotificationQueue.objects.filter(recipient=user, channel="email")


def soup(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser").main


# ---------------------------------------------------------------------------
# What happens at the deadline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["", "stripe", "paypal"])
def test_the_place_becomes_free_and_everybody_hears_it(
    event, waiting, treasurer, hourly_job, provider
):
    registration = unpaid(event, payment_provider=provider)

    hourly_job()
    hourly_job()

    assert is_closed(registration)
    assert state(registration) == ("cancelled", "expired")
    assert state(waiting) == ("registered", "pending")
    [mail] = mail_to(registration.user)
    assert mail.title == "Payment expired: Winter ride"
    day = date_format(timezone.localtime(registration.payment_expires_at), "DATETIME_FORMAT")
    assert f"was not paid by {day}, so the site has cancelled it" in mail.body
    assert "register again" in mail.body
    assert mail.url == event.url
    assert mail_to(waiting.user).get().title == "Spot available: Winter ride"
    # Nobody has to decide.
    assert not mail_to(treasurer).exists()
    assert not LatePayment.objects.exists()


def test_a_guest_hears_it_too(event, hourly_job, mailoutbox, client):
    registration = unpaid(event, user=None, email="guest@example.org")
    mailoutbox.clear()

    hourly_job()

    [mail] = mailoutbox
    assert mail.subject == "Payment expired: Winter ride"
    assert "so the site has cancelled it" in mail.body
    assert event.full_url in mail.body
    page = soup(client.get(guest_url(registration)))
    assert "so the site has cancelled it" in page.text
    assert not page.select("button[name=provider]")


def test_who_was_closed_can_register_again(event, hourly_job, client):
    registration = unpaid(event)
    hourly_job()
    client.force_login(registration.user)

    client.post(event.url + "register/", {**accepted_conditions(), "guests": 0})

    again = EventRegistration.objects.exclude(pk=registration.pk).get()
    assert again.holds_seats
    assert again.payment_expires_at > timezone.now()


@pytest.mark.parametrize(
    "fields",
    [
        {"late": -HOUR},
        {"payment_provider": "bank_transfer", "payment_reference": "EVT-1-1-R"},
        # The transfer that the person chose before can still be on its way.
        {"payment_provider": "stripe", "payment_reference": "EVT-1-1-R"},
        {"payment_provider": "", "payment_reference": "EVT-1-1-R"},
        {"payment_provider": "free"},
        {"payment_status": "paid"},
        {"payment_expires_at": None},
        {"status": "waitlist"},
    ],
    ids=[
        "in time", "transfer", "transfer, then a card", "transfer, nothing chosen", "for free",
        "paid", "no deadline", "waiting",
    ],
)  # fmt: skip
def test_the_others_stay(event, hourly_job, fields):
    EventRegistrationFactory(event=event, payment_status="paid")
    registration = unpaid(event, **fields)

    hourly_job()
    close_unpaid(registration.pk)
    hourly_job()

    assert not is_closed(registration)
    assert stored(registration).status == registration.status


@pytest.mark.parametrize("late", [2 * HOUR, DAY / 2], ids=["at the start", "before the start"])
def test_nothing_closes_when_the_event_has_started(treasurer, hourly_job, late):
    """Nobody could take the place any more, and the person may have paid there in cash."""
    event = EventPageFactory(base_fee=50, start_date=timezone.now() - 2 * HOUR)
    registration = unpaid(event, late=late)

    hourly_job()

    assert state(registration) == ("registered", "expired")
    assert mail_to(treasurer).get().title.startswith("Overdue payment")


@pytest.mark.parametrize("why", ["the event is offline", "no way to pay"])
def test_staff_decide_if_perhaps_nobody_could_pay(event, treasurer, hourly_job, shop, why):
    registration = unpaid(event)
    if why == "no way to pay":
        shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
        shop.save()
    else:
        event.unpublish()

    hourly_job()
    hourly_job()

    assert state(registration) == ("registered", "expired")
    assert mail_to(treasurer).get().title == "Overdue payment: Winter ride"
    assert not mail_to(registration.user).exists()


def test_what_staff_already_have_stays_with_them(event, treasurer, hourly_job):
    """For example from before the site closed anything."""
    registration = unpaid(event, payment_status="expired")

    hourly_job()

    assert state(registration) == ("registered", "expired")
    assert mail_to(treasurer).count() == 1


# ---------------------------------------------------------------------------
# A payment that is under way
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("opened", [CARD, PAYPAL], ids=["card", "paypal"])
def test_who_has_just_opened_the_payment_can_finish(event, hourly_job, paypal, expire, opened):
    paypal.order = "APPROVED"
    registration = unpaid(event, late=HOUR / 2, **opened)

    hourly_job()
    assert state(registration) == ("registered", "pending")

    an_hour_ago = timezone.now() - HOUR
    EventRegistration.objects.update(
        payment_expires_at=an_hour_ago, told_expires_at=an_hour_ago
    )
    hourly_job()
    assert is_closed(registration)


def test_the_page_of_stripe_is_closed_first(event, hourly_job, expire, treasurer):
    registration = unpaid(event, **CARD)
    expire.side_effect = lambda session: state(registration) == ("registered", "pending") or 1 / 0

    hourly_job()

    expire.assert_called_once_with("cs_1")
    assert is_closed(registration)
    assert stored(registration).payment_session_id == ""
    assert not mail_to(treasurer).exists()


def test_a_page_of_stripe_that_has_ended_needs_no_closing(event, hourly_job, stripe_session, expire):
    registration = unpaid(event, **CARD)
    stripe_session.status = "expired"

    hourly_job()

    assert is_closed(registration)
    expire.assert_not_called()


def test_somebody_is_paying_right_now(event, waiting, hourly_job, stripe_session, expire):
    """Stripe does not close the page during a payment."""
    registration = unpaid(event, **CARD)
    expire.side_effect = stripe.InvalidRequestError("A payment is in progress", "id")

    hourly_job()
    assert state(registration) == ("registered", "pending")

    stripe_session.payment_status, stripe_session.status = "paid", "complete"
    hourly_job()
    assert state(registration) == ("registered", "paid")
    assert state(waiting)[0] == "waitlist"


@pytest.mark.parametrize("late", [2 * HOUR, 3 * DAY])
def test_the_webhook_has_not_arrived_yet(event, hourly_job, stripe_session, expire, late):
    registration = unpaid(event, late=late, **CARD)
    stripe_session.payment_status, stripe_session.status = "paid", "complete"

    hourly_job()

    assert state(registration) == ("registered", "paid")
    expire.assert_not_called()
    assert not LatePayment.objects.exists()


def test_a_payment_that_stripe_is_still_checking(event, hourly_job, stripe_session, expire):
    registration = unpaid(event, **CARD)
    stripe_session.status = "complete"

    hourly_job()

    assert state(registration) == ("registered", "pending")


@pytest.mark.parametrize("opened", [CARD, PAYPAL], ids=["card", "paypal"])
def test_without_an_answer_the_registration_stays(
    event, treasurer, hourly_job, paypal, stripe_session, expire, opened
):
    registration = unpaid(event, **opened)
    stripe_session.retrieve.side_effect = stripe.APIConnectionError("down")
    paypal.order = 500

    hourly_job()
    assert state(registration) == ("registered", "pending")
    assert not mail_to(treasurer).exists()

    # After a day staff decide, and from then on only they do.
    EventRegistration.objects.update(payment_expires_at=timezone.now() - 25 * HOUR)
    hourly_job()
    hourly_job()
    assert state(registration) == ("registered", "expired")
    assert mail_to(treasurer).count() == 1

    stripe_session.retrieve.side_effect = None
    paypal.order = "APPROVED"
    hourly_job()
    assert state(registration) == ("registered", "expired")


@pytest.mark.parametrize("answer", ["CREATED", "APPROVED", 404])
def test_an_order_of_paypal_without_a_payment(event, hourly_job, paypal, answer):
    """The money moves only if the site takes it. An old order is not there any more."""
    registration = unpaid(event, **PAYPAL)
    paypal.order = answer

    hourly_job()

    assert is_closed(registration)
    assert paypal.asked == ["order"]


def test_money_that_paypal_took_and_nobody_wrote_down(event, hourly_job, paypal):
    """For example if the site stopped in the middle of the answer."""
    registration = unpaid(event, **PAYPAL)
    paypal.order = "COMPLETED"

    hourly_job()

    assert state(registration) == ("registered", "paid")


def test_a_payment_that_paypal_calls_pending_goes_to_staff(event, hourly_job, paypal):
    registration = unpaid(event, **PAYPAL)
    paypal.order = "PENDING"

    hourly_job()
    hourly_job()

    assert state(registration) == ("registered", "pending")
    assert LatePayment.objects.get().is_pending


@pytest.mark.parametrize("reason", ["unverified", "too_little"])
def test_a_payment_to_check_stops_the_time(event, hourly_job, paypal, reason):
    registration = unpaid(event, **PAYPAL)
    registration.late_payments.create(
        provider="paypal", session_id="ORDER-1", amount=20, reason="unverified"
    )
    paypal.capture = paypal.order = 500

    hourly_job()

    assert state(registration) == ("registered", "pending")


def test_the_payment_arrives_while_the_site_asks(event, waiting, hourly_job, paypal):
    registration = unpaid(event, **PAYPAL)
    paypal.order = "APPROVED"
    paypal.meanwhile = lambda: record_payment(
        "paypal", "ORDER-1", "CAP-1", registration_pk=registration.pk, amount=50
    )

    hourly_job()

    assert state(registration) == ("registered", "paid")
    assert state(waiting)[0] == "waitlist"
    assert not LatePayment.objects.exists()


@pytest.mark.parametrize("late, taken", [(HOUR / 4, True), (HOUR * 3 / 4, False)])
def test_who_comes_back_from_paypal(event, paypal, shop, late, taken):
    """In good time before the site closes the registration, or no money moves."""
    registration = unpaid(event, late=late, **PAYPAL)
    paypal.capture = "COMPLETED"

    assert settle_paypal_order(registration, shop) == ("paid" if taken else "unpaid")

    assert paypal.asked == (["capture"] if taken else [])


# ---------------------------------------------------------------------------
# At the last moment: see also test_closing_at_the_same_time.py
# ---------------------------------------------------------------------------


def test_the_transfer_chosen_at_the_last_moment_is_not_written_on_a_closed_one(event, client):
    """The page was opened before the deadline, and the site closed the registration meanwhile."""
    registration = unpaid(event, late=-HOUR)
    client.force_login(registration.user)
    address = events_area_url("payment_choice", args=[registration.pk])

    def close_meanwhile(*args):
        EventRegistration.objects.update(status="cancelled", payment_status="expired")
        return False

    with patch("apps.events.payment.is_late_for_transfer", side_effect=close_meanwhile):
        response = client.post(address, {"provider": "bank_transfer"}, follow=True)

    registration = stored(registration)
    assert (registration.payment_provider, registration.payment_reference) == ("", "")
    assert "IBAN" not in response.text
    assert not mail_to(registration.user).exists()


# ---------------------------------------------------------------------------
# After the deadline nobody can pay
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["member", "guest"])
@pytest.mark.parametrize("provider", ["stripe", "paypal", "bank_transfer"])
def test_the_site_takes_no_new_payment(client, event, stripe_session, paypal, who, provider):
    guest = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(event, late=HOUR / 60, **guest)
    if who == "guest":
        address = guest_url(registration)
    else:
        client.force_login(registration.user)
        address = events_area_url("payment_choice", args=[registration.pk])

    page = soup(client.get(address))
    assert "The time to pay is over" in page.text
    assert "cancels itself" in page.text
    assert page.find("dt", string="Deadline").find_next_sibling("dd").select_one(".badge")
    assert not page.select("button[name=provider]")
    assert "No way to pay is available" not in page.text

    answer = soup(client.post(address, {"provider": provider}, follow=True))

    assert "The time to pay is over" in answer.text
    assert "temporarily unavailable" not in answer.text
    stripe_session.create.assert_not_called()
    assert paypal.orders == []
    registration = stored(registration)
    assert (registration.payment_provider, registration.payment_reference) == ("", "")


def test_the_list_of_the_member_has_no_button_to_pay(client, event, hourly_job):
    registration = unpaid(event)
    client.force_login(registration.user)
    address = events_area_url("my_registrations")
    choice = events_area_url("payment_choice", args=[registration.pk])

    link = soup(client.get(address)).find("a", href=choice)
    assert link.get_text().startswith("View details")

    hourly_job()
    page = soup(client.get(address))
    assert not page.find("a", href=choice)
    assert "not paid in time" in page.text


def test_who_comes_back_too_late_reads_why(client, event):
    registration = unpaid(event, **PAYPAL)
    client.force_login(registration.user)

    page = soup(client.get(events_area_url("payment_cancel", args=[registration.pk])))

    assert "The time to pay is over" in page.text
    assert "Try again" not in page.text


# ---------------------------------------------------------------------------
# Money that arrives after the closing
# ---------------------------------------------------------------------------


def post_form(client, registration, **changes):
    """The form of the admin as the page shows it, with what staff change."""
    address = reverse("eventregistrations:edit", args=[registration.pk])
    form = soup(client.get(address)).select_one("form[method=post]:has([name=payment_amount])")
    data = {}
    for field in form.select("input[name], textarea[name], select[name]"):
        if field.name == "select":
            chosen = field.select_one("option[selected]")
            data[field["name"]] = chosen["value"] if chosen else ""
        elif field.name == "textarea":
            data[field["name"]] = field.get_text().strip()
        elif field.get("type") != "checkbox" or field.has_attr("checked"):
            data[field["name"]] = field.get("value", "")
    response = client.post(address, {**data, **changes})
    assert response.status_code == 302, response.context["form"].errors


def test_staff_find_the_payment_and_give_the_place_back(client, event, hourly_job, treasurer):
    registration = unpaid(event)
    hourly_job()
    NotificationQueue.objects.all().delete()

    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=50)

    assert state(registration) == ("cancelled", "paid")
    assert LatePayment.objects.get().reason == "no_place"
    assert mail_to(treasurer).get().title == "Payment to check: Winter ride"
    client.force_login(treasurer)
    page = soup(client.get(reverse("events_late_payments")))
    row = page.select_one("table.listing tbody tr")
    assert "The site had cancelled the registration, because nobody had paid in time." in row.text
    assert "change the status of the registration" in row.text

    post_form(client, registration, status="registered")

    registration = stored(registration)
    assert state(registration) == ("registered", "paid")
    assert registration.closed_by_site_at is None
    assert mail_to(registration.user).get().title == "Payment received: Winter ride"


def test_who_gets_the_place_back_has_new_days(client, event, hourly_job, treasurer):
    registration = unpaid(event)
    hourly_job()
    NotificationQueue.objects.all().delete()
    client.force_login(treasurer)

    post_form(client, registration, status="registered")
    hourly_job()

    registration = stored(registration)
    assert state(registration) == ("registered", "pending")
    assert registration.closed_by_site_at is None
    assert registration.payment_expires_at > timezone.now() + 4 * DAY
    [mail] = mail_to(registration.user)
    assert "has opened your registration for Winter ride again" in mail.body
    assert "Pay by " in mail.body


def test_who_cancels_later_did_not_close_by_itself(client, event, hourly_job, treasurer):
    registration = unpaid(event)
    hourly_job()
    client.force_login(treasurer)
    post_form(client, registration, status="registered")

    cancellations.cancel_registration(registration.pk)

    assert stored(registration).status == "cancelled"
    assert stored(registration).closed_by_site_at is None


@pytest.mark.parametrize("answer", ["staff", "paypal"])
def test_who_had_to_wait_for_an_answer_has_new_days(
    client, event, hourly_job, paypal, treasurer, answer
):
    """The page had said not to pay again."""
    registration = unpaid(event, **PAYPAL)
    late = registration.late_payments.create(
        provider="paypal", session_id="ORDER-1", amount=50, reason="unverified"
    )
    if answer == "paypal":
        paypal.capture, paypal.order = 422, "APPROVED"
    else:
        client.force_login(treasurer)
        client.post(
            reverse("events_late_payments"), {"payment": late.pk, "decision": "not_arrived"}
        )

    hourly_job()

    registration = stored(registration)
    assert state(registration) == ("registered", "pending")
    assert registration.payment_expires_at > timezone.now() + 4 * DAY
    [mail] = mail_to(registration.user)
    assert "You can choose again how to pay. Pay by " in mail.body


def test_who_gets_back_too_little_has_new_days(client, event, hourly_job, treasurer):
    registration = unpaid(event, **CARD)
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=20)
    client.force_login(treasurer)

    client.post(
        reverse("events_late_payments"),
        {"payment": LatePayment.objects.get().pk, "decision": "refunded"},
    )
    hourly_job()

    assert state(registration) == ("registered", "pending")
    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY


# ---------------------------------------------------------------------------
# Registrations from before, and by when to pay
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("starts_in", [30 * DAY, 25 * HOUR, 20 * HOUR])
def test_an_older_registration_gets_a_deadline_and_hears_it(hourly_job, starts_in):
    """Nobody is closed on the day of the update, however near the event is."""
    event = EventPageFactory(title="Winter ride", base_fee=50, start_date=timezone.now() + starts_in)
    registration = unpaid(event, payment_expires_at=None)

    hourly_job()
    hourly_job()

    registration = stored(registration)
    assert state(registration) == ("registered", "pending")
    left = registration.payment_expires_at - timezone.now()
    assert left > min(starts_in, DAY) - HOUR / 60
    told = mail_to(registration.user)
    if registration.closes_by_itself:
        assert "then cancels itself" in told.get().body
        assert told.get().title == "Still to pay: Winter ride"
    else:
        assert not told.exists()


def test_an_older_guest_hears_it_too(event, hourly_job, mailoutbox):
    unpaid(event, payment_expires_at=None, user=None, email="guest@example.org")
    mailoutbox.clear()

    hourly_job()
    hourly_job()

    [mail] = mailoutbox
    assert mail.subject == "Still to pay: Winter ride"
    assert "then cancels itself" in mail.body


def test_two_runs_give_one_deadline(event, hourly_job):
    registration = unpaid(event, payment_expires_at=None)

    expire_pending_bank_transfers()
    hourly_job()  # the worker finds both in the queue
    first = stored(registration).payment_expires_at
    hourly_job()

    assert stored(registration).payment_expires_at == first
    assert mail_to(registration.user).count() == 1


def test_a_deadline_from_before_the_update_starts_again(event, hourly_job):
    """Nobody had told the person that the site closes the registration."""
    from importlib import import_module

    from django.apps import apps

    near = [unpaid(event), unpaid(event, late=-HOUR, **CARD)]
    others = [
        unpaid(event, late=-HOUR, payment_provider="bank_transfer", payment_reference="EVT-1"),
        unpaid(event, late=-HOUR, payment_provider="stripe", payment_reference="EVT-2"),
        unpaid(event, payment_status="expired"),
    ]
    before = [stored(registration).payment_expires_at for registration in others]
    migration = import_module("apps.events.migrations.0016_closed_by_the_site")

    migration.start_the_days_again(apps, None)
    hourly_job()

    for registration in near:
        assert state(registration) == ("registered", "pending")
        assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
        assert "then cancels itself" in mail_to(registration.user).get().body
    assert [stored(registration).payment_expires_at for registration in others] == before


@pytest.mark.parametrize("who", ["member", "guest"])
@pytest.mark.parametrize(
    "starts_in, time_left, closes",
    [(30 * DAY, 5 * DAY, True), (30 * HOUR, DAY, True), (20 * HOUR, 20 * HOUR, False)],
)
def test_the_form_says_by_when_to_pay(client, who, starts_in, time_left, closes):
    accepted_conditions()
    before = timezone.now()
    event = EventPageFactory(base_fee=50, start_date=before + starts_in)
    if who == "member":
        client.force_login(ClubUserFactory())

    page = soup(client.get(event.url + "register/"))

    text = page.find(id="pay-by").text
    days = {date_format(timezone.localtime(now + time_left)) for now in (before, timezone.now())}
    assert any(f"Pay by {day}" in text for day in days)
    assert ("cancels itself" in text) == closes
    assert page.find(id="pay-by-later").has_attr("hidden")


def test_who_goes_on_the_waiting_list_reads_about_the_place_first(client):
    accepted_conditions()
    event = EventPageFactory(base_fee=50, max_attendees=1)
    EventRegistrationFactory(event=event)

    page = soup(client.get(event.url + "register/"))

    assert page.find(id="pay-by").has_attr("hidden")
    assert not page.find(id="pay-by-later").has_attr("hidden")
    assert "cancels itself" in page.find(id="pay-by-later").text


def test_the_form_promises_nothing_without_a_way_to_pay(client, shop):
    shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    accepted_conditions()

    assert not soup(client.get(EventPageFactory(base_fee=50).url + "register/")).find(id="pay-by")


def test_a_guest_with_only_the_transfer_is_never_closed(client, shop, hourly_job):
    """The transfer starts with the registration, so the form does not say that it closes."""
    shop.stripe_test_enabled = shop.paypal_test_enabled = False
    shop.save()
    event = EventPageFactory(base_fee=50)
    accepted_conditions()

    text = soup(client.get(event.url + "register/")).find(id="pay-by").text

    assert "after that day the club can cancel the registration" in text
    assert "cancels itself" not in text


# ---------------------------------------------------------------------------
# What staff see
# ---------------------------------------------------------------------------


MARK = "Cancelled by the site: not paid in time"


def test_staff_see_which_ones_the_site_has_closed(client, event, hourly_job, treasurer):
    closed = unpaid(event)
    hourly_job()
    cancelled = EventRegistrationFactory(event=event, status="cancelled")
    client.force_login(treasurer)
    listing = reverse("eventregistrations:index")

    def rows(**filters):
        table = soup(client.get(listing, filters)).select("table.listing tbody tr")
        found = {}
        for row in table:
            for registration in (closed, cancelled):
                edit = reverse("eventregistrations:edit", args=[registration.pk])
                if row.select(f'a[href*="{edit}"]'):
                    found[registration.pk] = MARK in row.text
        return found

    assert rows() == {closed.pk: True, cancelled.pk: False}
    assert rows(closed_by_site="true") == {closed.pk: True}
    assert rows(closed_by_site="false") == {cancelled.pk: False}

    shown = listing + "?closed_by_site=true"
    for page in ("wagtailadmin_home", "events_late_payments"):
        html = client.get(reverse(page)).text
        assert f'href="{shown}"' in html
        assert "1 registration" in html


def test_the_home_page_of_staff_forgets_it_after_a_week(client, event, hourly_job, treasurer):
    unpaid(event)
    hourly_job()
    EventRegistration.objects.update(closed_by_site_at=timezone.now() - 8 * DAY)
    client.force_login(treasurer)

    assert "closed_by_site=true" not in client.get(reverse("wagtailadmin_home")).text
    assert "closed_by_site=true" in client.get(reverse("events_late_payments")).text


def test_the_registration_says_when_it_was_closed(client, event, hourly_job, treasurer):
    registration = unpaid(event)
    hourly_job()
    client.force_login(treasurer)

    page = soup(client.get(reverse("eventregistrations:edit", args=[registration.pk])))

    moment = timezone.localtime(stored(registration).closed_by_site_at)
    assert "Cancelled by the site on" in page.text
    assert date_format(moment, "DATETIME_FORMAT") in page.text
