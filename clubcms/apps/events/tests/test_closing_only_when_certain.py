"""
The site closes an unpaid registration only when it is certain. Otherwise staff decide.

Certain means: the person was told until when to pay, could pay until then and has paid nothing,
and nobody of the staff has settled the matter by hand. See apps/events/closing.py.
"""

from smtplib import SMTPException
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Permission
from django.core import mail as post
from django.core.mail import EmailMultiAlternatives
from django.db.models import F
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Site

from apps.events import cancellations, tasks
from apps.events.guests import guest_url
from apps.events.models import CheckoutFailure, EventRegistration
from apps.events.payment import record_payment
from apps.events.signals import send_registration_email
from apps.events.tests.test_unpaid_registrations_close import (
    CARD,
    DAY,
    HOUR,
    PAYPAL,
    is_closed,
    mail_to,
    post_form,
    soup,
    state,
    stored,
    unpaid,
)
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.notifications.tasks import process_notification_queue

pytestmark = pytest.mark.django_db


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
    return EventPageFactory(title="Winter ride", base_fee=50)


@pytest.fixture()
def mail_server():
    """Works, until ``down`` is set."""

    class Server:
        down = False

    send = EmailMultiAlternatives.send

    def maybe(message, *args, **kwargs):
        if Server.down:
            raise SMTPException("no answer")
        return send(message, *args, **kwargs)

    with patch.object(EmailMultiAlternatives, "send", maybe):
        yield Server


def time_passes(registration, delta):
    """The moments that count for this registration are that much earlier."""
    EventRegistration.objects.filter(pk=registration.pk).update(
        payment_expires_at=F("payment_expires_at") - delta,
        told_expires_at=F("told_expires_at") - delta,
    )
    NotificationQueue.objects.update(sent_at=F("sent_at") - delta)


def is_with_staff(registration, treasurer, why):
    """Nothing closed, and staff read why it is up to them."""
    assert state(registration) == ("registered", "expired") or (
        state(registration) == ("confirmed", "expired")
    )
    [notice] = mail_to(treasurer)
    assert notice.title == "Overdue payment: Winter ride"
    return why in notice.body


# ---------------------------------------------------------------------------
# Was the person told?
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("off", ["email_notifications", "event_updates"])
def test_who_wants_no_emails_is_not_closed(event, treasurer, hourly_job, off):
    member = ClubUserFactory(**{off: False})
    registration = unpaid(event, user=member, payment_expires_at=None, told_expires_at=None)

    hourly_job()
    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    time_passes(registration, 6 * DAY)
    hourly_job()
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")
    assert not mail_to(member).exists()


def test_a_guest_without_an_address_is_not_closed(event, treasurer, hourly_job):
    """Staff wrote down who registered on the phone."""
    registration = unpaid(event, user=None, payment_expires_at=None, told_expires_at=None)

    hourly_job()
    time_passes(registration, 6 * DAY)
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")


@pytest.mark.parametrize("who", ["member", "guest"])
def test_the_days_start_when_the_message_leaves(event, hourly_job, mail_server, mailoutbox, who):
    guest = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(event, payment_expires_at=None, told_expires_at=None, **guest)
    mail_server.down = True
    hourly_job()
    time_passes(registration, 4 * DAY)
    assert stored(registration).payment_expires_at < timezone.now() + 2 * DAY
    mailoutbox.clear()

    mail_server.down = False
    hourly_job()
    hourly_job()

    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    [mail] = mailoutbox
    assert mail.subject == "Still to pay: Winter ride"
    assert "then cancels itself" in mail.body

    time_passes(registration, 6 * DAY)
    hourly_job()
    assert is_closed(registration)


@pytest.mark.parametrize("who", ["member", "guest"])
def test_staff_decide_if_the_message_never_leaves(
    event, treasurer, hourly_job, mail_server, who
):
    guest = {"user": None, "email": "wrong@example.org"} if who == "guest" else {}
    registration = unpaid(event, payment_expires_at=None, told_expires_at=None, **guest)
    mail_server.down = True

    hourly_job()
    hourly_job()
    time_passes(registration, 6 * DAY)
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")


def test_the_message_of_the_registration_fails_in_the_queue(event, hourly_job, mail_server):
    """It said the deadline, and nobody has read it."""
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_expires_at=timezone.now() + 5 * DAY
    )
    mail_server.down = True
    process_notification_queue()
    assert mail_to(registration.user).get().status == "failed"
    time_passes(registration, 3 * DAY)

    mail_server.down = False
    hourly_job()

    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    assert mail_to(registration.user).filter(status="sent").count() == 1


@pytest.mark.parametrize("ended", ["failed", "sent"])
def test_a_message_that_is_not_there_any_more_is_no_proof(event, treasurer, hourly_job, ended):
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_expires_at=timezone.now() + 5 * DAY
    )
    NotificationQueue.objects.update(status=ended, sent_at=timezone.now())
    NotificationQueue.objects.all().delete()

    time_passes(registration, 6 * DAY)
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")


def test_a_message_in_the_queue_is_not_sent_twice(event, hourly_job):
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_expires_at=timezone.now() + 5 * DAY
    )

    hourly_job()
    process_notification_queue()
    hourly_job()

    assert mail_to(registration.user).count() == 1
    time_passes(registration, 6 * DAY)
    hourly_job()
    assert is_closed(registration)


def test_a_day_written_by_staff_is_told(event, hourly_job):
    registration = unpaid(event, late=-5 * DAY)
    day = timezone.now() + 2 * DAY
    EventRegistration.objects.update(payment_expires_at=day)

    hourly_job()

    assert stored(registration).payment_expires_at == day
    assert "then cancels itself" in mail_to(registration.user).get().body


def test_less_than_a_day_written_by_staff_is_too_little(event, treasurer, hourly_job):
    registration = unpaid(event, late=-5 * DAY)
    EventRegistration.objects.update(payment_expires_at=timezone.now() + 2 * HOUR)

    hourly_job()
    assert not mail_to(registration.user).exists()
    EventRegistration.objects.update(payment_expires_at=timezone.now() - HOUR)
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")


def test_saving_the_form_is_not_another_deadline(client, event, treasurer, hourly_job):
    """The form has no seconds."""
    deadline = (timezone.now() + 2 * DAY).replace(second=42)
    registration = unpaid(event, payment_expires_at=deadline)
    client.force_login(treasurer)
    post_form(client, registration, notes="Comes by train")
    assert stored(registration).payment_expires_at != deadline

    hourly_job()
    assert not mail_to(registration.user).exists()
    time_passes(registration, 2 * DAY + HOUR)
    hourly_job()

    assert is_closed(registration)


def test_a_message_that_left_late_is_sent_again(event, hourly_job):
    """The worker stood still, and the person has lost a part of the days."""
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_expires_at=timezone.now() + DAY
    )
    process_notification_queue()
    NotificationQueue.objects.update(created_at=F("sent_at") - 7 * HOUR)

    hourly_job()

    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    assert mail_to(registration.user).filter(status="sent").count() == 2


def test_a_demo_site_sends_nothing_and_closes_nothing(event, treasurer, hourly_job, settings):
    settings.DEMO_SITE = True
    registration = unpaid(event, payment_expires_at=None, told_expires_at=None)

    hourly_job()
    time_passes(registration, 6 * DAY)
    hourly_job()

    assert state(registration) == ("registered", "expired")


# ---------------------------------------------------------------------------
# What staff settled by hand
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("was", ["paid", "refunded"])
def test_staff_put_the_payment_back_to_pending(client, event, treasurer, hourly_job, was):
    """Paid in cash, then a passenger came too: the panel itself asks for this step."""
    registration = unpaid(event)
    client.force_login(treasurer)
    post_form(client, registration, payment_status="paid")
    if was == "refunded":
        post_form(client, registration, payment_status="refunded")
    NotificationQueue.objects.all().delete()
    post_form(client, registration, payment_status="pending", payment_amount="65.00")

    hourly_job()
    hourly_job()

    assert state(registration) == ("registered", "pending")
    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    [mail] = mail_to(registration.user)
    assert mail.title == "Still to pay: Winter ride"
    assert "is not complete. If you have already paid, write to the club" in mail.body
    assert "cancels itself" not in mail.body

    time_passes(registration, 6 * DAY)
    hourly_job()
    assert is_with_staff(registration, treasurer, "had been paid before")


@pytest.mark.parametrize("who", ["member", "guest"])
def test_the_page_says_it_to_who_had_paid_before(client, event, treasurer, who):
    fields = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(event, late=-DAY, **fields)
    address = guest_url(registration)
    if who == "member":
        address = events_area_url("payment_choice", args=[registration.pk])
    visitor = type(client)()
    if who == "member":
        visitor.force_login(registration.user)
    sentence = "If you have already paid, write to the club before you pay again."
    assert sentence not in soup(visitor.get(address)).text

    client.force_login(treasurer)
    post_form(client, registration, payment_status="paid")
    assert sentence not in soup(visitor.get(address, follow=True)).text
    post_form(client, registration, payment_status="pending", payment_amount="65.00")

    page = soup(visitor.get(address))
    assert page.select("button[name=provider]") and sentence in page.text


def test_staff_give_more_time(client, event, treasurer, hourly_job):
    """They set what was overdue back to pending, and the old deadline is still in the form."""
    registration = unpaid(event, payment_status="expired")
    client.force_login(treasurer)
    post_form(client, registration, payment_status="pending")

    hourly_job()

    assert state(registration) == ("registered", "pending")
    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    assert "then cancels itself" in mail_to(registration.user).get().body


def test_the_club_still_has_a_part(client, event, treasurer, hourly_job, paypal):
    """The money of a provider stays in the book, whatever staff write."""
    registration = unpaid(event, **PAYPAL)
    record_payment("paypal", "ORDER-1", "CAP-1", registration_pk=registration.pk, amount=50)
    NotificationQueue.objects.all().delete()
    client.force_login(treasurer)
    post_form(
        client, registration,
        payment_status="pending", payment_amount="65.00", payment_provider="", payment_id="",
        payment_session_id="",
    )  # fmt: skip

    hourly_job()

    [mail] = mail_to(registration.user)
    assert "received 50.00 € of 65.00 €" in mail.body
    assert "nothing" not in mail.body and "cancels itself" not in mail.body

    time_passes(registration, 6 * DAY)
    hourly_job()
    assert is_with_staff(registration, treasurer, "has some money written down")


def test_a_payment_with_the_test_keys_is_no_money_but_not_nothing(
    client, event, treasurer, hourly_job
):
    """The person got a confirmation. The whole price can be paid on the site, for real."""
    registration = unpaid(event, **PAYPAL)
    record_payment(
        "paypal", "ORDER-1", "CAP-1", registration_pk=registration.pk, amount=50, is_test=True
    )
    NotificationQueue.objects.all().delete()
    client.force_login(treasurer)
    post_form(
        client, registration,
        payment_status="pending", payment_provider="", payment_id="", payment_session_id="",
    )  # fmt: skip

    hourly_job()

    [mail] = mail_to(registration.user)
    assert "If you have already paid, write to the club" in mail.body
    assert "has received" not in mail.body
    client.force_login(registration.user)
    page = soup(client.get(events_area_url("payment_choice", args=[registration.pk])))
    assert page.select("button[name=provider]") and "has received" not in page.text

    time_passes(registration, 6 * DAY)
    hourly_job()
    assert is_with_staff(registration, treasurer, "had been paid before")


@pytest.mark.parametrize("answer", ["COMPLETED", 404], ids=["same account", "other account"])
def test_who_has_paid_everything_is_not_asked_for_the_rest(
    client, event, treasurer, hourly_job, paypal, answer
):
    """Staff set it to pending by mistake. PayPal tells it only to the account that has the money."""
    is_test = answer == "COMPLETED"
    paypal.order = answer
    registration = unpaid(event, **PAYPAL)
    record_payment(
        "paypal", "ORDER-1", "CAP-1", registration_pk=registration.pk, amount=50, is_test=is_test
    )
    NotificationQueue.objects.all().delete()
    client.force_login(treasurer)
    post_form(client, registration, payment_status="pending")

    hourly_job()

    asked_to_pay = mail_to(registration.user).filter(title__startswith="Still to pay")
    assert not asked_to_pay.exists()
    if is_test:
        assert state(registration) == ("registered", "paid")
        return
    time_passes(registration, 6 * DAY)
    hourly_job()
    hourly_job()
    assert is_with_staff(registration, treasurer, "PayPal does not tell the site")
    assert stored(registration).payment_session_id == "ORDER-1"


def test_the_admin_shows_nothing_where_there_is_no_value(client, event, treasurer):
    registration = unpaid(event)
    client.force_login(treasurer)

    page = soup(client.get(reverse("eventregistrations:edit", args=[registration.pk])))

    shown = [field.text.strip() for field in page.select("[aria-readonly=true]")]
    assert shown == ["", ""]


def test_paid_again_at_once_is_no_news(client, event, treasurer, hourly_job):
    registration = unpaid(event)
    client.force_login(treasurer)
    for status in ("paid", "pending", "paid"):
        post_form(client, registration, payment_status=status)
    NotificationQueue.objects.all().delete()

    hourly_job()

    assert state(registration) == ("registered", "paid")
    assert not mail_to(registration.user).exists()


def test_other_changes_of_the_staff_tell_nobody(client, event, treasurer, hourly_job):
    """The form has no seconds, so every save changes the deadline a little."""
    registration = unpaid(event, late=-3 * DAY)
    client.force_login(treasurer)
    post_form(client, registration, notes="Vegetarian")

    hourly_job()

    assert not mail_to(registration.user).exists()


def test_staff_write_a_day_that_is_too_near(event, treasurer, hourly_job):
    """An hour is too little to hear it and pay."""
    registration = unpaid(event, late=-5 * DAY)
    EventRegistration.objects.update(payment_expires_at=timezone.now() + HOUR)

    hourly_job()
    assert not mail_to(registration.user).exists()
    time_passes(registration, 2 * HOUR)
    hourly_job()

    assert is_with_staff(registration, treasurer, "could not tell the person until when to pay")


def test_who_has_paid_a_part_does_not_pay_the_whole_price_again(client, event):
    registration = unpaid(event, payment_status="paid", late=-DAY)
    EventRegistration.objects.update(payment_status="pending", payment_amount=65)
    client.force_login(registration.user)

    page = soup(client.get(events_area_url("payment_choice", args=[registration.pk])))

    assert not page.select("button[name=provider]")
    assert "To pay, write to the club" in page.text


def test_who_was_confirmed_by_staff_is_not_closed(event, treasurer, hourly_job):
    registration = unpaid(event, status="confirmed")

    hourly_job()

    assert is_with_staff(registration, treasurer, "has confirmed it by hand")


@pytest.mark.parametrize("opened", [CARD, PAYPAL], ids=["card", "paypal"])
def test_staff_read_the_reason_when_the_provider_has_answered(
    event, treasurer, hourly_job, paypal, expire_page, opened
):
    paypal.order = "CREATED"
    registration = unpaid(event, status="confirmed", **opened)

    hourly_job()

    assert is_with_staff(registration, treasurer, "has confirmed it by hand")
    assert "does not tell" not in mail_to(treasurer).get().body


def test_an_event_that_is_free_now_closes_nobody(event, treasurer, hourly_job):
    registration = unpaid(event)
    event.base_fee = 0
    event.save()

    hourly_job()

    assert is_with_staff(registration, treasurer, "has no price any more")


# ---------------------------------------------------------------------------
# The event moves
# ---------------------------------------------------------------------------


def test_the_event_moves_later(hourly_job):
    """Who registered on the last day had time until the start."""
    start = timezone.now() + HOUR
    event = EventPageFactory(title="Winter ride", base_fee=50, start_date=start)
    registration = unpaid(event, payment_expires_at=start, told_expires_at=start)

    event.start_date = start + 20 * DAY
    event.save_revision().publish()
    hourly_job()

    registration = stored(registration)
    assert state(registration) == ("registered", "pending")
    assert registration.payment_expires_at > timezone.now() + 4 * DAY
    assert "then cancels itself" in mail_to(registration.user).get().body


def test_the_event_moves_earlier(event, hourly_job):
    far, near = unpaid(event, late=-20 * DAY), unpaid(event, late=-DAY)
    before = stored(near).payment_expires_at

    event.start_date = timezone.now() + 4 * DAY
    event.save_revision().publish()
    hourly_job()

    left = stored(far).payment_expires_at - timezone.now()
    assert 2 * DAY < left < 3 * DAY
    assert "then cancels itself" in mail_to(far.user).get().body
    assert stored(near).payment_expires_at == before
    assert not mail_to(near.user).exists()


def test_staff_hear_about_a_transfer_before_the_event_that_moved_earlier(event, hourly_job):
    transfer = {"payment_provider": "bank_transfer", "payment_reference": "EVT-1"}
    registration = unpaid(event, late=-20 * DAY, **transfer)

    event.start_date = timezone.now() + 4 * DAY
    event.save()
    hourly_job()

    assert stored(registration).payment_expires_at == event.start_date - DAY
    assert not mail_to(registration.user).exists()


def test_the_event_moves_to_tomorrow_and_staff_hear_about_the_transfer_now(
    event, treasurer, hourly_job
):
    transfer = {"payment_provider": "bank_transfer", "payment_reference": "EVT-1"}
    registration = unpaid(event, late=-20 * DAY, **transfer)

    event.start_date = timezone.now() + 12 * HOUR
    event.save()
    hourly_job()

    assert mail_to(treasurer).get().title == "Overdue bank transfer: Winter ride"
    assert timezone.now() - stored(registration).payment_expires_at < HOUR


def test_only_the_date_that_counts_moves_the_deadline(event, hourly_job):
    italian = translate(event, "it")
    registration = unpaid(italian, late=-DAY)
    before = stored(registration).payment_expires_at

    italian.start_date += 20 * DAY
    italian.save()
    event.start_date += 20 * DAY
    event.save_revision()  # a draft
    assert stored(registration).payment_expires_at == before

    event.save_revision().publish()
    hourly_job()
    assert stored(registration).payment_expires_at > before + DAY


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_provider": "bank_transfer", "payment_reference": "EVT-1"},
        {"payment_status": "expired"},
    ],
    ids=["transfer", "with staff"],
)
def test_the_event_moves_and_these_stay(event, hourly_job, fields):
    registration = unpaid(event, late=-DAY, **fields)
    before = stored(registration).payment_expires_at

    event.start_date += 20 * DAY
    event.save()
    hourly_job()

    assert stored(registration).payment_expires_at == before


def test_another_change_of_the_event_moves_nothing(event, hourly_job):
    registration = unpaid(event, late=-DAY)
    before = stored(registration).payment_expires_at

    event.title = "Spring ride"
    event.save()
    hourly_job()

    assert stored(registration).payment_expires_at == before
    assert not mail_to(registration.user).exists()


# ---------------------------------------------------------------------------
# The place goes to who waits, and the person who lost it hears it
# ---------------------------------------------------------------------------


def test_a_promotion_that_fails_is_made_later(hourly_job):
    event = EventPageFactory(title="Winter ride", max_attendees=1, base_fee=50)
    registration = unpaid(event)
    waiting = EventRegistrationFactory(event=event, status="waitlist", payment_amount=50)
    mail_to(waiting.user).delete()

    stopped = RuntimeError("stopped")
    with (
        patch.object(cancellations, "promote_from_waitlist", side_effect=stopped),
        patch.object(tasks, "promote_from_waitlist", side_effect=stopped),
    ):
        hourly_job()
    assert is_closed(registration)
    assert mail_to(registration.user).get().title == "Payment expired: Winter ride"
    assert state(waiting)[0] == "waitlist"

    hourly_job()
    hourly_job()

    assert state(waiting)[0] == "registered"
    assert mail_to(waiting.user).get().title == "Spot available: Winter ride"


def test_the_waiting_list_of_an_event_that_is_over_stays(hourly_job):
    event = EventPageFactory(max_attendees=1, start_date=timezone.now() - HOUR)
    waiting = EventRegistrationFactory(event=event, status="waitlist")

    hourly_job()

    assert state(waiting)[0] == "waitlist"


@pytest.mark.parametrize("digest", ["immediate", "weekly"])
def test_the_news_does_not_wait(event, hourly_job, mailoutbox, digest):
    member = ClubUserFactory(digest_frequency=digest)
    unpaid(event, user=member)
    for _n in range(5):
        NotificationQueue.objects.create(
            recipient=member, notification_type="news_published", channel="email",
            status="sent", sent_at=timezone.now(), title="News", body="-",
        )

    hourly_job()
    process_notification_queue()

    assert [mail.subject for mail in mailoutbox] == ["Payment expired: Winter ride"]


# ---------------------------------------------------------------------------
# Could the person pay?
# ---------------------------------------------------------------------------


def try_to_pay(client, registration, provider):
    client.force_login(registration.user)
    address = events_area_url("payment_choice", args=[registration.pk])
    return client.post(address, {"provider": provider}, follow=True)


@pytest.mark.parametrize("provider", ["stripe", "paypal"])
def test_nobody_could_pay(client, event, treasurer, hourly_job, stripe_session, paypal, provider):
    """Wrong keys: every attempt answers the same."""
    tried, other = unpaid(event, late=-DAY), unpaid(event, late=-DAY)
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    with patch("apps.events.payment.create_paypal_order", side_effect=RuntimeError("wrong key")):
        page = try_to_pay(client, tried, provider)
    assert "temporarily unavailable" in page.text

    for registration in (tried, other):
        time_passes(registration, DAY + 2 * HOUR)
    hourly_job()

    for registration in (tried, other):
        assert state(registration) == ("registered", "expired")
    notices = mail_to(treasurer)
    assert notices.count() == 2
    assert all("did not open" in notice.body for notice in notices)

    client.force_login(treasurer)
    name = {"stripe": "Stripe", "paypal": "PayPal"}[provider]
    assert f"Payments with {name} do not work" in client.get(reverse("wagtailadmin_home")).text


def test_it_was_too_late_for_the_only_way_to_pay(shop, treasurer, hourly_job):
    """A transfer cannot start on the last day, and the deadline was later than that."""
    shop.stripe_test_enabled = shop.paypal_test_enabled = False
    shop.save()
    event = EventPageFactory(
        title="Winter ride", base_fee=50, start_date=timezone.now() + 12 * HOUR
    )
    registration = unpaid(event)

    hourly_job()

    assert is_with_staff(registration, treasurer, "could not pay")


def test_payments_work_again(client, event, treasurer, hourly_job, stripe_session, expire_page):
    tried, other, third = (unpaid(event, late=-DAY) for _n in range(3))
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    try_to_pay(client, tried, "stripe")
    stripe_session.create.side_effect = None
    try_to_pay(client, other, "stripe")

    for registration in (tried, other, third):
        time_passes(registration, DAY + 2 * HOUR)
    hourly_job()

    # Who could not pay does not know that it works now.
    assert state(tried) == ("registered", "expired")
    assert is_closed(other) and is_closed(third)
    client.force_login(treasurer)
    assert "do not work" not in client.get(reverse("wagtailadmin_home")).text


def test_a_provider_that_is_off_does_not_stop_the_site(
    client, event, shop, treasurer, hourly_job, stripe_session
):
    """Nobody can open a payment there any more, so nobody can show that it works again."""
    tried, other = unpaid(event, late=-DAY), unpaid(event, late=-DAY)
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    try_to_pay(client, tried, "stripe")
    client.force_login(treasurer)
    assert "Payments with Stripe do not work" in client.get(reverse("wagtailadmin_home")).text

    shop.stripe_test_enabled = False
    shop.save()
    assert "do not work" not in client.get(reverse("wagtailadmin_home")).text
    for registration in (tried, other):
        time_passes(registration, DAY + 2 * HOUR)
    hourly_job()

    # Perhaps who tried had paid there.
    assert state(tried) == ("registered", "expired")
    assert is_closed(other)


@pytest.mark.parametrize("who", ["member", "guest"])
def test_the_message_did_not_say_that_the_site_cancels(
    client, event, hourly_job, stripe_session, who
):
    """While the payments did not work. Then somebody else could pay."""
    tried = unpaid(event, late=-DAY)
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    try_to_pay(client, tried, "stripe")
    fields = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = EventRegistrationFactory(
        event=event, payment_amount=50, payment_expires_at=timezone.now() + 2 * DAY, **fields
    )
    if who == "guest":
        send_registration_email(registration)
    process_notification_queue()
    first = the_mails(registration)
    assert "the club can cancel" in first[-1] and "cancels itself" not in first[-1]

    stripe_session.create.side_effect = None
    try_to_pay(client, tried, "stripe")
    hourly_job()
    hourly_job()

    mails = the_mails(registration)
    assert len(mails) == len(first) + 1 and "cancels itself" in mails[-1]
    assert stored(registration).payment_expires_at > timezone.now() + 4 * DAY
    time_passes(registration, 3 * DAY)
    hourly_job()
    assert state(registration) == ("registered", "pending")
    time_passes(registration, 3 * DAY)
    hourly_job()
    assert is_closed(registration)


def the_mails(registration):
    if registration.user:
        return [mail.body for mail in mail_to(registration.user).order_by("pk")]
    return [mail.body for mail in post.outbox if mail.to == [registration.email]]


def has_all_the_days_again(registration, hourly_job):
    """The person hears it once, and the site cancels nothing before."""
    hourly_job()
    hourly_job()
    left = stored(registration).payment_expires_at - timezone.now()
    mails = the_mails(registration)
    return left > 4 * DAY and len(mails) == 1 and "then cancels itself" in mails[0]


@pytest.mark.parametrize("late", [-HOUR, HOUR / 2], ids=["an hour before", "just after"])
def test_the_event_comes_back_online_near_the_deadline(event, hourly_job, late):
    registration = unpaid(event, late=late)
    event.unpublish()

    event.save_revision().publish()

    assert has_all_the_days_again(registration, hourly_job)


def test_an_event_can_go_online_before_there_is_a_site(event):
    event.unpublish()
    Site.objects.all().delete()

    event.save_revision().publish()

    assert type(event).objects.get(pk=event.pk).live


def test_an_event_that_was_online_in_another_language_gives_no_days(event, hourly_job):
    italian = translate(event, "it")
    registration = unpaid(event, late=-HOUR)
    before = stored(registration).payment_expires_at

    event.unpublish()
    event.save_revision().publish()
    italian.save_revision().publish()
    hourly_job()

    assert stored(registration).payment_expires_at == before


def test_the_event_comes_back_online_and_a_transfer_keeps_its_deadline(event, hourly_job):
    transfer = {"payment_provider": "bank_transfer", "payment_reference": "EVT-1"}
    registration = unpaid(event, late=-HOUR, **transfer)
    before = stored(registration).payment_expires_at

    event.unpublish()
    event.save_revision().publish()
    hourly_job()

    assert stored(registration).payment_expires_at == before


@pytest.mark.parametrize("late", [-HOUR, HOUR / 2], ids=["an hour before", "just after"])
def test_the_site_has_a_way_to_pay_again(event, shop, hourly_job, late):
    registration = unpaid(event, late=late)
    shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()

    shop.paypal_test_enabled = True
    shop.save()

    assert has_all_the_days_again(registration, hourly_job)


def test_one_more_way_to_pay_gives_no_days(event, shop, hourly_job):
    registration = unpaid(event, late=-HOUR)
    before = stored(registration).payment_expires_at
    shop.paypal_test_enabled = False
    shop.save()

    shop.paypal_test_enabled = True
    shop.save()
    hourly_job()

    assert stored(registration).payment_expires_at == before


def test_the_only_way_to_pay_did_not_work_and_there_is_another_one(
    client, event, shop, hourly_job, stripe_session
):
    shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    tried, other = unpaid(event, late=-HOUR), unpaid(event, late=-HOUR)
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    try_to_pay(client, tried, "stripe")

    shop.stripe_test_enabled, shop.paypal_test_enabled = False, True
    shop.save()

    assert has_all_the_days_again(other, hourly_job)


def test_a_failure_that_comes_again_has_its_own_day(client, event, hourly_job, stripe_session):
    """The admin says since when, and the time before that did not stop anybody."""
    registration, other = unpaid(event, late=-DAY), unpaid(event, late=-DAY)
    wrong = stripe.AuthenticationError("wrong key")
    stripe_session.create.side_effect = wrong
    try_to_pay(client, registration, "stripe")
    stripe_session.create.side_effect = None
    try_to_pay(client, other, "stripe")
    CheckoutFailure.objects.update(failed_at=timezone.now() - 9 * DAY)

    stripe_session.create.side_effect = wrong
    try_to_pay(client, registration, "stripe")

    failure = CheckoutFailure.objects.get()
    assert not failure.is_solved and failure.failed_at > timezone.now() - HOUR


def test_the_only_way_to_pay_works_after_days(client, event, shop, hourly_job, stripe_session):
    """Until now nobody could pay. Who has opened the payment has the days too."""
    shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    tried, third = unpaid(event, late=-HOUR), unpaid(event, late=-HOUR)
    stripe_session.create.side_effect = stripe.AuthenticationError("wrong key")
    try_to_pay(client, tried, "stripe")
    CheckoutFailure.objects.update(failed_at=timezone.now() - 2 * DAY)

    stripe_session.create.side_effect = None
    try_to_pay(client, tried, "stripe")

    assert has_all_the_days_again(third, hourly_job)
    assert stored(tried).payment_expires_at > timezone.now() + 4 * DAY


def test_who_has_to_try_twice_gives_no_days_to_everybody(
    client, event, shop, hourly_job, stripe_session
):
    shop.paypal_test_enabled = shop.bank_transfer_enabled = False
    shop.save()
    tried, other = unpaid(event, late=-HOUR), unpaid(event, late=-HOUR)
    before = stored(other).payment_expires_at
    stripe_session.create.side_effect = stripe.APIConnectionError("no answer")
    try_to_pay(client, tried, "stripe")
    stripe_session.create.side_effect = None
    try_to_pay(client, tried, "stripe")

    hourly_job()

    assert stored(other).payment_expires_at == before
    assert not mail_to(other.user).exists()


def test_who_tries_again_and_can_pay(client, event, hourly_job, stripe_session, expire_page):
    registration = unpaid(event, late=-DAY)
    stripe_session.create.side_effect = stripe.APIConnectionError("no answer")
    try_to_pay(client, registration, "stripe")
    stripe_session.create.side_effect = None
    try_to_pay(client, registration, "stripe")

    time_passes(registration, DAY + 2 * HOUR)
    hourly_job()

    assert is_closed(registration)


@pytest.fixture()
def expire_page(stripe_session):
    with patch("stripe.checkout.Session.expire") as expire:
        yield expire


@pytest.mark.parametrize("seen", ["before the deadline", "after it"])
def test_the_account_of_stripe_has_changed(
    event, treasurer, hourly_job, stripe_session, expire_page, seen
):
    """The new one does not know the page. Perhaps somebody paid in the old one."""
    registration = unpaid(event, late=-DAY if seen == "before the deadline" else 2 * HOUR, **CARD)
    stripe_session.retrieve.side_effect = stripe.InvalidRequestError(
        "No such session", "id", code="resource_missing"
    )
    hourly_job()
    if seen == "before the deadline":
        assert state(registration) == ("registered", "pending")
        time_passes(registration, DAY + 2 * HOUR)
        hourly_job()

    assert is_with_staff(registration, treasurer, "did not open")


@pytest.mark.parametrize("fields, name", [(CARD, "Stripe"), (PAYPAL, "PayPal")])
def test_staff_read_that_the_provider_does_not_answer(
    client, event, treasurer, hourly_job, stripe_session, paypal, fields, name
):
    registration = unpaid(event, late=26 * HOUR, **fields)
    stripe_session.retrieve.side_effect = stripe.APIConnectionError("no answer")
    paypal.order = None

    with patch("apps.events.payment.get_paypal_access_token", side_effect=RuntimeError("down")):
        hourly_job()

    assert is_with_staff(registration, treasurer, f"{name} does not tell the site")
    assert "paid nothing" not in mail_to(treasurer).get().body
    client.force_login(treasurer)
    page = soup(client.get(reverse("events_transfer_decision", args=[registration.pk])))
    assert f"{name} does not tell the site" in page.text


# ---------------------------------------------------------------------------
# What the person reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["certain", "not told", "confirmed", "no way to pay"])
@pytest.mark.parametrize("who", ["member", "guest"])
def test_the_page_says_what_the_site_does(client, event, shop, who, why):
    fields = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(event, late=HOUR / 60, **fields)
    if why == "not told":
        EventRegistration.objects.update(told_expires_at=None)
    elif why == "confirmed":
        EventRegistration.objects.update(status="confirmed")
    elif why == "no way to pay":
        shop.stripe_test_enabled = shop.paypal_test_enabled = shop.bank_transfer_enabled = False
        shop.save()
    address = guest_url(registration)
    if who == "member":
        client.force_login(registration.user)
        address = events_area_url("payment_choice", args=[registration.pk])

    text = soup(client.get(address)).text

    assert ("cancels itself" in text) == (why == "certain")
    assert ("Write to the club: it decides" in text) == (why != "certain")


def test_the_form_promises_only_what_the_site_does(client, event):
    from apps.factories import accepted_conditions

    accepted_conditions()
    client.force_login(ClubUserFactory(email_notifications=False))

    text = soup(client.get(event.url + "register/")).find(id="pay-by").text

    assert "after that day the club can cancel the registration" in text


@pytest.mark.parametrize("who", ["member", "guest"])
@pytest.mark.parametrize("provider", ["bank_transfer", "stripe"])
def test_after_the_deadline_a_transfer_does_not_become_a_card(
    client, event, stripe_session, paypal, who, provider
):
    """Who chose a transfer keeps the place, but pays nothing more from the site."""
    fields = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(
        event, payment_provider=provider, payment_reference="EVT-1", **fields
    )
    address = guest_url(registration)
    if who == "member":
        client.force_login(registration.user)
        address = events_area_url("payment_choice", args=[registration.pk])

    page = soup(client.get(address))
    assert not page.select("button[name=provider]")
    assert "write to the club before you pay" in page.text
    for way in ("stripe", "paypal"):
        client.post(address, {"provider": way})

    stripe_session.create.assert_not_called()
    assert paypal.orders == []


def test_the_page_of_stripe_ends_with_the_deadline_of_a_transfer(
    event, hourly_job, worker, stripe_session, expire_page
):
    registration = unpaid(
        event, payment_provider="bank_transfer", payment_reference="EVT-1",
        payment_session_id="cs_1",
    )

    hourly_job()
    worker()

    assert state(registration) == ("registered", "expired")
    expire_page.assert_called_with("cs_1")


# ---------------------------------------------------------------------------
# The update
# ---------------------------------------------------------------------------


def test_a_translation_with_an_old_date_hides_nobody(event):
    """The date of the original counts, and the page used can have another one."""
    from importlib import import_module

    from django.apps import apps

    italian = translate(event, "it")
    type(event).objects.filter(pk=italian.pk).update(start_date=timezone.now() - 90 * DAY)
    registration = unpaid(italian)

    migration = import_module("apps.events.migrations.0016_closed_by_the_site")
    migration.start_the_days_again(apps, None)

    assert stored(registration).payment_expires_at is None


def test_a_closing_is_checked_once_more_with_the_lock(event):
    """The rule counts at the last moment too, whoever calls."""
    registration = unpaid(event, status="confirmed")

    assert not cancellations.cancel_registration(registration.pk, by_the_site=True)
    assert state(registration) == ("confirmed", "pending")
