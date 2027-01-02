"""
The confirmation of a payment: what it says, in the email and on the page of the registration.

And the day of the payment and of the refund, which the site writes down for it.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, override
from wagtail.models import Locale, Site

from apps.events.cancellations import cancel_registration
from apps.events.guests import guest_url
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import decide, payment_details, record_payment
from apps.events.signals import send_registration_email
from apps.events.transfers import mark_payment_received
from apps.events.utils import events_area_url
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.notifications.models import NotificationQueue
from apps.website.models import SiteSettings
from apps.website.models.settings import club_name

pytestmark = pytest.mark.django_db

NOT_FOR_TAXES = "This is not a tax document."
LEGAL_NAME = "Testville Motorcycle Club ASD"
NEW_YEAR = date(2027, 1, 1)


@pytest.fixture(autouse=True)
def site(events_area_page, payment_settings):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"site_name": "Riders of Testville"})
    return site


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """In Rome it is already the first of January. ``clock`` goes to another time."""

    def move(*moment):
        now = datetime(*moment, tzinfo=UTC)
        monkeypatch.setattr("django.utils.timezone.now", lambda: now)

    move(2026, 12, 31, 23, 30)
    return move


@pytest.fixture()
def event():
    return EventPageFactory(
        title="Winter ride", base_fee=50, start_date=timezone.now() + timedelta(days=30)
    )


def to_pay(event, **fields):
    values = {"payment_amount": 50, "payment_provider": "", **fields}
    return EventRegistrationFactory(event=event, **values)


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def words(text):
    return " ".join(text.split())


def pay(registration, provider="stripe", amount=50):
    record_payment(provider, "session_1", "pay_1", registration_pk=registration.pk, amount=amount)


@pytest.fixture()
def treasurer(client):
    user = ClubUserFactory(username="treasurer", is_staff=True)
    codenames = ["access_admin", "change_eventregistration", "add_eventregistration"]
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    client.force_login(user)
    return client


@pytest.fixture()
def edit(treasurer):
    """Save the form of the admin with some fields changed."""

    def save(registration, **changes):
        values = {
            name: value
            for name, value in model_to_dict(stored(registration)).items()
            if value is not None and value is not False
        }
        url = reverse("eventregistrations:edit", args=[registration.pk])
        response = treasurer.post(url, {**values, **changes})
        assert response.status_code == 302, response.context["form"].errors
        return stored(registration)

    return save


# ---------------------------------------------------------------------------
# What the person reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "provider, way", [("stripe", "Credit / Debit Card"), ("paypal", "PayPal")]
)
def test_the_email_of_a_member_is_the_confirmation(
    event, provider, way, django_capture_on_commit_callbacks
):
    registration = to_pay(event)
    NotificationQueue.objects.all().delete()

    with django_capture_on_commit_callbacks(execute=True):
        pay(registration, provider)

    _sentence, *lines = NotificationQueue.objects.get(recipient=registration.user).body.split("\n")
    assert lines == [
        "",
        "Amount paid: 50.00 €",
        "Paid on: 1 Jan 2027",
        f"Way of paying: {way}",
        "Club: Riders of Testville",
        "",
        NOT_FOR_TAXES,
    ]


def test_the_email_of_a_guest_says_the_same(event, mailoutbox, django_capture_on_commit_callbacks):
    registration = to_pay(event, user=None, email="guest@example.org")
    mailoutbox.clear()

    with django_capture_on_commit_callbacks(execute=True):
        pay(registration)

    [mail] = mailoutbox
    html = BeautifulSoup(mail.alternatives[0].content, "html.parser").get_text(" ")
    for text in (words(mail.body), words(html)):
        for part in [
            "Winter ride",
            "Amount paid 50.00 €",
            "Paid on 1 Jan 2027",
            "Way of paying Credit / Debit Card",
            "Club Riders of Testville",
            NOT_FOR_TAXES,
        ]:
            assert part in text


@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_it_has_the_legal_name_of_the_club_in_every_language(
    site, event, language, client, mailoutbox, django_capture_on_commit_callbacks
):
    SiteSettings.objects.filter(site=site).update(legal_name=LEGAL_NAME)
    if language != "en":
        locale, _created = Locale.objects.get_or_create(language_code=language)
        event = event.copy_for_translation(locale, copy_parents=True)
        event.live = True
        event.save()
    registration = to_pay(event, user=None, email="guest@example.org")
    mailoutbox.clear()

    with django_capture_on_commit_callbacks(execute=True):
        pay(registration)

    with override(language):
        club, not_for_taxes = gettext("Club"), gettext(NOT_FOR_TAXES)
    page = BeautifulSoup(client.get(guest_url(registration)).content, "html.parser")
    assert page.html["lang"] == language
    for text in (mailoutbox[0].body, page.get_text(" ")):
        assert f"{club} {LEGAL_NAME}" in words(text)
        assert not_for_taxes in words(text)


def test_a_member_reads_the_legal_name_too(site, event, client, django_capture_on_commit_callbacks):
    SiteSettings.objects.filter(site=site).update(legal_name=LEGAL_NAME)
    registration = to_pay(event)
    NotificationQueue.objects.all().delete()

    with django_capture_on_commit_callbacks(execute=True):
        pay(registration)

    assert f"Club: {LEGAL_NAME}\n" in NotificationQueue.objects.get().body
    client.force_login(registration.user)
    page = client.get(events_area_url("payment_success", args=[registration.pk]))
    assert f"<dd>{LEGAL_NAME}</dd>" in page.text
    # Everywhere else the club has the name that people know.
    assert MoneyMovement.objects.get().site_name == club_name(site=site) == "Riders of Testville"


def test_a_legal_name_of_spaces_is_none(site, event):
    SiteSettings.objects.filter(site=site).update(legal_name=" ")
    registration = to_pay(event)
    pay(registration)

    assert ("Club", "Riders of Testville") in payment_details(stored(registration))


def test_the_other_emails_to_a_guest_say_nothing_of_it(event, mailoutbox):
    paid = to_pay(event, user=None, email="guest@example.org", payment_status="paid")
    mailoutbox.clear()

    send_registration_email(stored(paid))

    [mail] = mailoutbox
    assert "Amount 50.00 €" in words(mail.body)
    assert NOT_FOR_TAXES not in mail.body


def test_the_page_of_a_member_shows_it_and_the_list_goes_there(event, client):
    registration = to_pay(event)
    client.force_login(registration.user)
    address = events_area_url("payment_success", args=[registration.pk])
    my_registrations = events_area_url("my_registrations")
    assert NOT_FOR_TAXES not in client.get(address).text
    assert f'href="{address}"' not in client.get(my_registrations).text

    pay(registration)

    page = BeautifulSoup(client.get(address).content, "html.parser")
    details = page.find("h2", string="Payment").find_next("dl")
    names = [name.get_text() for name in details.find_all("dt")]
    values = [value.get_text() for value in details.find_all("dd")]
    assert dict(zip(names, values, strict=True)) == {
        "Amount paid": "50.00 €",
        "Paid on": "1 Jan 2027",
        "Way of paying": "Credit / Debit Card",
        "Club": "Riders of Testville",
    }
    assert NOT_FOR_TAXES in page.get_text()
    assert f'href="{address}"' in client.get(my_registrations).text


def test_the_page_of_a_guest_shows_it_and_still_names_nobody(event, client):
    registration = to_pay(
        event, user=None, email="guest@example.org", first_name="Ottoline", last_name="Visitor"
    )
    address = guest_url(registration)
    assert NOT_FOR_TAXES not in client.get(address).text

    pay(registration)

    text = client.get(address).text
    for part in [NOT_FOR_TAXES, "Amount paid", "1 Jan 2027", "Riders of Testville"]:
        assert part in text
    assert "Ottoline" not in text and "guest@example.org" not in text


def test_money_given_back_is_no_longer_confirmed(event, client):
    registration = to_pay(event, user=None, email="guest@example.org")
    pay(registration)
    EventRegistration.objects.update(payment_status="refunded")

    assert NOT_FOR_TAXES not in client.get(guest_url(registration)).text


def test_an_old_payment_has_no_day(event, client):
    """The site did not write it down. The rest is true."""
    registration = to_pay(event, payment_status="paid")
    client.force_login(registration.user)

    text = client.get(events_area_url("payment_success", args=[registration.pk])).text

    assert NOT_FOR_TAXES in text and "Outside the site" in text
    assert "Paid on" not in text


# ---------------------------------------------------------------------------
# The days
# ---------------------------------------------------------------------------


def test_the_site_writes_the_day_here_not_in_greenwich(event):
    by_card, by_transfer = to_pay(event), to_pay(event, payment_provider="bank_transfer")

    pay(by_card)
    assert mark_payment_received(by_transfer.pk)

    assert stored(by_card).paid_on == stored(by_transfer).paid_on == NEW_YEAR


def test_a_payment_that_staff_accept_has_the_day_when_it_came(event):
    registration = to_pay(event)
    pay(registration, amount=20)
    LatePayment.objects.update(received_at=timezone.now() - timedelta(days=3))

    assert decide(LatePayment.objects.get().pk, "kept")

    assert stored(registration).paid_on == date(2026, 12, 29)


def test_who_cancels_leaves_the_day_of_the_payment(event, clock):
    registration = to_pay(event)
    pay(registration)

    clock(2027, 1, 9, 12)
    cancel_registration(registration.pk, by_the_person=True)
    late = LatePayment.objects.get()
    assert decide(late.pk, "refunded")

    assert late.paid_on == NEW_YEAR
    assert stored(registration).paid_on == NEW_YEAR
    assert stored(registration).refunded_on == date(2027, 1, 9)


def test_staff_can_write_the_day_of_the_bank(edit, event):
    registration = to_pay(event)

    assert edit(registration, payment_status="paid").paid_on == NEW_YEAR
    assert edit(registration, paid_on="2026-12-28").paid_on == date(2026, 12, 28)

    refunded = edit(registration, payment_status="refunded")
    assert (refunded.paid_on, refunded.refunded_on) == (date(2026, 12, 28), NEW_YEAR)


def test_a_payment_marked_by_mistake_leaves_no_day(edit, event):
    registration = to_pay(event)
    edit(registration, payment_status="paid")

    assert edit(registration, payment_status="pending").paid_on is None


def test_an_old_payment_does_not_become_one_of_today(edit, event):
    registration = to_pay(event, payment_status="paid")

    assert edit(registration, guest_names="Anna").paid_on is None


def test_staff_add_a_registration_that_is_already_paid(treasurer, event):
    response = treasurer.post(
        reverse("eventregistrations:add"),
        {
            "event": event.pk,
            "email": "guest@example.org",
            "status": "registered",
            "guests": 0,
            "payment_status": "paid",
            "payment_amount": 50,
        },
    )

    assert response.status_code == 302, response.context["form"].errors
    assert EventRegistration.objects.get().paid_on == NEW_YEAR
