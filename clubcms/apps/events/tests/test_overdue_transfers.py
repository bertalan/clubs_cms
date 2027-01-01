"""
A bank transfer that does not arrive in time: the site tells staff, staff decide.

The registration keeps its places until then.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django_q.models import OrmQ

from apps.events.guests import guest_url
from apps.events.models import EventRegistration
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.utils import events_area_url
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.notifications.services import build_email_html

pytestmark = pytest.mark.django_db

HOUR = timedelta(hours=1)


def allow(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))


@pytest.fixture()
def treasurer():
    user = ClubUserFactory(username="treasurer", is_staff=True)
    allow(user, "access_admin", "change_eventregistration")
    return user


@pytest.fixture()
def event():
    return EventPageFactory(title="Winter ride", max_attendees=2, base_fee=50)


def unpaid(event, **fields):
    values = {
        "payment_provider": "bank_transfer",
        "payment_reference": "EVT-00001-ABCD",
        "payment_amount": 50,
        "payment_expires_at": timezone.now() - HOUR,
        "guests": 1,
        **fields,
    }
    registration = EventRegistrationFactory(event=event, **values)
    NotificationQueue.objects.all().delete()
    return registration


def state(registration):
    registration = EventRegistration.objects.get(pk=registration.pk)
    return registration.status, registration.payment_status


def notices(user):
    return NotificationQueue.objects.filter(recipient=user)


def decision_url(registration):
    return reverse("events_transfer_decision", args=[registration.pk])


# ---------------------------------------------------------------------------
# What the person reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status, shown", [("expired", "Expired"), ("pending", None)])
@pytest.mark.parametrize("provider", ["bank_transfer", "stripe"])
@pytest.mark.parametrize("who", ["member", "guest"])
def test_a_deadline_that_is_over_says_so(
    client, event, events_area_page, payment_settings, who, provider, status, shown
):
    """The page showed a day in the past and not a word about it."""
    guest = {"user": None, "email": "guest@example.org"} if who == "guest" else {}
    registration = unpaid(event, payment_provider=provider, payment_status=status, **guest)
    if who == "guest":
        address = guest_url(registration)
    else:
        client.force_login(registration.user)
        address = events_area_url("payment_choice", args=[registration.pk])

    page = BeautifulSoup(client.get(address).content, "html.parser").main

    deadline = page.find("dt", string="Deadline").find_next_sibling("dd")
    badge = deadline.select_one(".badge")
    assert (badge and badge.get_text(strip=True)) == shown
    # The site takes the money until staff cancel the registration.
    said = page.get_text().count("You can still pay until the club cancels the registration.")
    assert said == (1 if shown else 0)


def test_who_cannot_pay_on_the_site_reads_what_to_do(
    client, events_area_page, payment_settings
):
    """After the event a card pays nothing any more."""
    over = EventPageFactory(base_fee=50, start_date=timezone.now() - timedelta(days=9))
    registration = unpaid(
        over, payment_provider="stripe", payment_reference="", payment_status="expired"
    )
    client.force_login(registration.user)

    page = client.get(events_area_url("payment_choice", args=[registration.pk])).text

    assert "You can still pay" not in page
    assert "Write to the club: it decides about your registration." in page


def test_while_a_payment_is_in_doubt_nobody_reads_to_pay(
    client, event, events_area_page, payment_settings
):
    registration = unpaid(
        event, payment_provider="paypal", payment_reference="", payment_status="expired"
    )
    registration.late_payments.create(provider="paypal", amount=50, reason="unverified")
    client.force_login(registration.user)

    page = client.get(events_area_url("payment_choice", args=[registration.pk])).text

    assert "Expired" in page
    assert "You can still pay" not in page


# ---------------------------------------------------------------------------
# The hourly job
# ---------------------------------------------------------------------------


def test_the_site_cancels_nothing_and_tells_staff_once(event, treasurer):
    editor = ClubUserFactory(is_staff=True)
    ClubUserFactory(is_superuser=True, is_active=False)
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    registration = unpaid(event)

    assert expire_pending_bank_transfers() == 1
    assert expire_pending_bank_transfers() == 0

    assert state(registration) == ("registered", "expired")
    # The places are still taken.
    assert event.registrations.holding_seats().seats() == 2
    assert state(waiting)[0] == "waitlist"
    notice = NotificationQueue.objects.get()
    assert notice.recipient == treasurer
    assert notice.title == "Overdue bank transfer: Winter ride"
    assert "EVT-00001-ABCD" in notice.body
    assert notice.url == decision_url(registration)
    assert f'{notice.url}"' in build_email_html(notice)
    assert not notices(registration.user).exists()
    assert not notices(editor).exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_expires_at": timezone.now() + 100 * HOUR},
        {"payment_status": "paid"},
        {"status": "cancelled"},
        {"status": "waitlist"},
    ],
    ids=["in time", "paid", "cancelled", "waiting"],
)
def test_other_registrations_are_left_alone(event, treasurer, fields):
    registration = unpaid(event, **fields)
    before = state(registration)

    assert expire_pending_bank_transfers() == 0

    assert state(registration) == before
    assert not NotificationQueue.objects.exists()


def test_a_card_payment_that_was_only_opened_does_not_stop_the_time(event, treasurer):
    registration = unpaid(event, payment_provider="stripe")

    assert expire_pending_bank_transfers() == 1

    assert state(registration) == ("registered", "expired")
    # The transfer that the person chose before can still be on its way.
    assert notices(treasurer).get().title == "Overdue bank transfer: Winter ride"


def test_a_notice_that_fails_is_tried_again(event, treasurer):
    registration = unpaid(event)

    with patch(
        "apps.notifications.services.create_notification", side_effect=RuntimeError
    ):
        assert expire_pending_bank_transfers() == 1
    assert state(registration) == ("registered", "expired")
    assert not notices(treasurer).exists()

    for _hour in range(2):
        assert expire_pending_bank_transfers() == 0
    assert notices(treasurer).count() == 1


@pytest.mark.parametrize("outcome, count", [("sent", 1), ("failed", 2), ("skipped", 2)])
def test_a_notice_that_did_not_leave_is_tried_again(event, treasurer, outcome, count):
    unpaid(event)
    expire_pending_bank_transfers()
    notices(treasurer).update(status=outcome)

    expire_pending_bank_transfers()

    assert notices(treasurer).count() == count


def test_the_notice_does_not_depend_on_personal_choices(event, treasurer):
    """It is part of the work, and in a weekly digest it could arrive after the event."""
    treasurer.email_notifications = treasurer.event_updates = False
    treasurer.digest_frequency = "weekly"
    treasurer.save()
    unpaid(event)

    expire_pending_bank_transfers()

    assert notices(treasurer).get().scheduled_for is None


@pytest.mark.parametrize("missing", ["person", "email address", "access to the admin"])
def test_the_site_tries_again_until_somebody_can_be_told(event, missing, caplog):
    person = ClubUserFactory(is_staff=True)
    allow(person, "access_admin", "change_eventregistration")
    if missing == "person":
        person.is_active = False
    elif missing == "email address":
        person.email = ""
    else:
        person.user_permissions.remove(Permission.objects.get(codename="access_admin"))
    person.save()
    registration = unpaid(event)

    expire_pending_bank_transfers()

    assert state(registration) == ("registered", "expired")
    assert not NotificationQueue.objects.exists()
    assert "Nobody can be told" in caplog.text

    new = ClubUserFactory(is_staff=True)
    allow(new, "access_admin", "change_eventregistration")
    expire_pending_bank_transfers()

    assert notices(new).count() == 1


def test_an_event_that_is_over_needs_no_notice(treasurer):
    """The first run on a site finds registrations of events that ended long ago."""
    event = EventPageFactory(start_date=timezone.now() - 48 * HOUR)
    registration = unpaid(event)

    assert expire_pending_bank_transfers() == 1

    assert state(registration) == ("registered", "expired")
    assert not NotificationQueue.objects.exists()


# ---------------------------------------------------------------------------
# The decision of staff
# ---------------------------------------------------------------------------


def test_staff_find_the_overdue_registrations(client, event, treasurer):
    overdue = unpaid(event, payment_status="expired", payment_reference="OVERDUE")
    unpaid(event, payment_reference="IN-TIME", payment_expires_at=timezone.now() + HOUR)
    # Cancelled by the site, before staff decided.
    unpaid(event, payment_status="expired", status="cancelled")
    client.force_login(treasurer)

    response = client.get(reverse("eventregistrations:index"), {"overdue": "true"})

    assert [r.pk for r in response.context["object_list"]] == [overdue.pk]
    assert decision_url(overdue) in response.text
    edit = client.get(reverse("eventregistrations:edit", args=[overdue.pk]))
    assert decision_url(overdue) in edit.text


def test_the_page_shows_what_to_check(client, event, treasurer):
    registration = unpaid(event, payment_status="expired")
    client.force_login(treasurer)

    html = client.get(decision_url(registration)).text

    assert "Winter ride" in html
    assert "EVT-00001-ABCD" in html
    assert registration.user.get_visible_name(viewer=treasurer) in html
    assert 'value="received"' in html
    assert 'value="cancel"' in html


@pytest.mark.parametrize("payment_status", ["pending", "expired"])
def test_the_transfer_arrived(client, event, treasurer, payment_status):
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    registration = unpaid(event, payment_status=payment_status)
    client.force_login(treasurer)

    client.post(decision_url(registration), {"decision": "received"})

    assert state(registration) == ("registered", "paid")
    assert state(waiting)[0] == "waitlist"
    assert expire_pending_bank_transfers() == 0


@pytest.mark.parametrize(
    "session, closed", [("cs_1", [("cs_1",)]), ("ORDER-1", []), ("", [])]
)
def test_the_open_page_of_stripe_is_closed(client, event, treasurer, session, closed):
    """The person had opened it and then chose the transfer."""
    registration = unpaid(event, payment_session_id=session)
    client.force_login(treasurer)

    client.post(decision_url(registration), {"decision": "received"})

    assert state(registration) == ("registered", "paid")
    close = "apps.events.payment.close_stripe_checkout"
    assert [q.task["args"] for q in OrmQ.objects.all() if q.task["func"] == close] == closed


def test_the_transfer_arrived_after_an_attempt_with_a_card(client, event, treasurer):
    registration = unpaid(event, payment_status="expired", payment_provider="stripe")
    client.force_login(treasurer)

    assert 'value="received"' in client.get(decision_url(registration)).text
    client.post(decision_url(registration), {"decision": "received"})

    registration.refresh_from_db()
    assert registration.payment_status == "paid"
    assert registration.payment_provider == "bank_transfer"


def test_the_page_shows_the_date_of_the_original(client, event, treasurer):
    """The translation can keep an old date until staff update it."""
    translation = translate(event, "it")
    type(event).objects.filter(pk=translation.pk).update(
        start_date=event.start_date + 24 * 90 * HOUR
    )
    registration = unpaid(type(event).objects.get(pk=translation.pk), payment_status="expired")
    client.force_login(treasurer)

    html = client.get(decision_url(registration)).text

    assert date_format(timezone.localtime(event.start_date)) in html


def test_staff_cancel_the_registration(client, event, treasurer):
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    registration = unpaid(event, payment_status="expired")
    client.force_login(treasurer)

    client.post(decision_url(registration), {"decision": "cancel"})

    assert state(registration) == ("cancelled", "expired")
    assert state(waiting)[0] == "registered"
    notice = notices(registration.user).get()
    assert notice.title == "Payment expired: Winter ride"
    assert "has been cancelled" in notice.body
    assert notices(waiting.user).filter(notification_type="waitlist_promoted").exists()


def test_a_guest_hears_about_the_cancellation(client, event, treasurer, mailoutbox):
    registration = unpaid(
        event, payment_status="expired", user=None, email="guest@example.org"
    )
    client.force_login(treasurer)

    client.post(decision_url(registration), {"decision": "cancel"})

    [mail] = mailoutbox
    assert mail.to == ["guest@example.org"]
    assert mail.subject == "Payment expired: Winter ride"
    html = mail.alternatives[0].content
    assert "has been cancelled" in html
    assert "has been confirmed" not in html
    assert "Bank Transfer Payment Required" not in html


def test_nothing_to_tell_about_an_event_that_is_over(client, treasurer):
    event = EventPageFactory(start_date=timezone.now() - 48 * HOUR, max_attendees=2)
    waiting = EventRegistrationFactory(event=event, status="waitlist")
    registration = unpaid(event, payment_status="expired")
    client.force_login(treasurer)

    client.post(decision_url(registration), {"decision": "cancel"})

    assert state(registration)[0] == "cancelled"
    assert state(waiting)[0] == "waitlist"
    assert not NotificationQueue.objects.exists()


@pytest.mark.parametrize("decision", ["received", "cancel", "other", None])
@pytest.mark.parametrize(
    "fields",
    [
        {"payment_status": "paid"},
        {"status": "cancelled", "payment_status": "expired"},
        {"payment_provider": "stripe", "payment_status": "pending"},
    ],
    ids=["paid", "cancelled", "card"],
)
def test_an_old_page_decides_nothing(client, event, treasurer, fields, decision):
    registration = unpaid(event, **fields)
    before = state(registration)
    client.force_login(treasurer)

    page = client.get(decision_url(registration))
    client.post(decision_url(registration), {"decision": decision} if decision else {})

    assert 'name="decision"' not in page.text
    assert state(registration) == before
    assert not NotificationQueue.objects.exists()


def test_a_transfer_in_time_cannot_be_cancelled_as_overdue(client, event, treasurer):
    registration = unpaid(event, payment_expires_at=timezone.now() + HOUR)
    client.force_login(treasurer)

    assert 'value="cancel"' not in client.get(decision_url(registration)).text
    client.post(decision_url(registration), {"decision": "cancel"})

    assert state(registration) == ("registered", "pending")


def test_the_decision_needs_the_permission(client, event):
    registration = unpaid(event, payment_status="expired")
    editor = ClubUserFactory(is_staff=True)
    editor.user_permissions.add(
        *Permission.objects.filter(
            codename__in=["access_admin", "view_eventregistration"]
        )
    )
    client.force_login(editor)

    for decision in ("received", "cancel"):
        client.post(decision_url(registration), {"decision": decision})
    page = client.get(decision_url(registration))

    assert page.status_code == 302
    assert state(registration) == ("registered", "expired")
    index = client.get(reverse("eventregistrations:index"))
    assert index.status_code == 200
    assert decision_url(registration) not in index.text


# ---------------------------------------------------------------------------
# The person, after the deadline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["bank_transfer", "stripe"])
def test_the_person_cannot_move_the_deadline_that_passed(
    client, event, events_area_page, payment_settings, provider
):
    registration = unpaid(event, payment_status="expired", payment_provider=provider)
    client.force_login(registration.user)
    payment = events_area_url("payment_choice", args=[registration.pk])

    response = client.post(payment, {"provider": "bank_transfer"})

    assert response.url == events_area_url(
        "bank_transfer_instructions", args=[registration.pk]
    )
    stored = EventRegistration.objects.get(pk=registration.pk)
    assert stored.payment_expires_at == registration.payment_expires_at
    assert not NotificationQueue.objects.exists()


@patch("apps.events.payment.capture_paypal_order")
def test_a_cancelled_registration_takes_no_money(
    capture, client, event, events_area_page, payment_settings
):
    registration = unpaid(
        event,
        payment_provider="paypal",
        payment_session_id="ORDER-1",
        status="cancelled",
        payment_status="expired",
    )
    client.force_login(registration.user)

    response = client.get(reverse("events:paypal_return", args=[registration.pk]))

    assert response.url == events_area_url("payment_cancel", args=[registration.pk])
    capture.assert_not_called()
