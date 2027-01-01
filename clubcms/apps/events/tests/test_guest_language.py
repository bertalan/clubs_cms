"""Every email to a guest is in the language of the page where the guest registered."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from wagtail.models import Locale, Page, Site

from apps.events import cancellations, guests, payment, utils
from apps.events.models import EventRegistration
from apps.factories import (
    EventPageFactory,
    EventRegistrationFactory,
    translate,
    write_in_the_book,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def site_address():
    for language in ("it", "de"):
        Locale.objects.get_or_create(language_code=language)
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()
    cache.clear()


@pytest.fixture
def event():
    """An event in Italian only."""
    page = translate(EventPageFactory(title="Ride", slug="ride"), "it")
    page.title, page.slug = "Raduno", "raduno"
    page.save_revision().publish()
    Page.objects.get(slug="ride").delete()
    page.refresh_from_db()
    return page


def register(client, event, address):
    response = client.post(
        address,
        {
            "first_name": "Ada", "last_name": "Rossi", "email": "ada@example.org",
            "guests": 0, "form_ts": 1,
        },
    )
    assert response.status_code == 302, response.context["form"].errors
    return EventRegistration.objects.get(event=event)


def language_of(message):
    html = message.alternatives[0].content
    return html.partition('<html lang="')[2][:2]


@pytest.mark.parametrize("language, address", [
    ("de", "/de/it/raduno/register/"),
    ("it", "/it/raduno/register/"),
])
def test_the_registration_keeps_the_language_of_the_page(client, event, language, address):
    assert register(client, event, address).language == language


def test_a_member_has_a_language_in_the_profile_and_not_here(client, event, active_member):
    client.force_login(active_member)

    assert register(client, event, "/de/it/raduno/register/").language == ""


def paid(registration):
    registration.payment_status, registration.payment_provider = "paid", "stripe"
    registration.payment_amount = registration.paid_amount = 20
    registration.payment_session_id = "cs_1"
    registration.save()
    write_in_the_book(registration)
    payment.tell_payment_arrived(EventRegistration.objects.get(pk=registration.pk))


def closed_by_the_site(registration):
    registration.status, registration.payment_status = "cancelled", "expired"
    registration.closed_by_site_at = timezone.now()
    cancellations._tell_the_person(registration)


def still_to_pay(registration):
    registration.payment_status, registration.payment_amount = "pending", 20
    registration.payment_expires_at = timezone.now() + timedelta(days=2)
    payment.tell_to_pay(registration)


EMAILS = [
    paid,
    closed_by_the_site,
    still_to_pay,
    cancellations._tell_the_person,
    utils._announce_promotion,
]


@pytest.mark.parametrize("tell", EMAILS)
@pytest.mark.parametrize("stored, expected, place", [
    ("de", "de", "/de/it/raduno/"),
    ("it", "it", "/it/raduno/"),
    # As before: the language of the event.
    ("", "it", "/it/raduno/"),
    # A language that the site no longer has.
    ("pt", "it", "/it/raduno/"),
])
def test_every_email_has_that_language(event, mailoutbox, tell, stored, expected, place):
    registration = EventRegistrationFactory(
        event=event, user=None, email="ada@example.org", language=stored
    )
    mailoutbox.clear()

    tell(EventRegistration.objects.get(pk=registration.pk))

    (message,) = mailoutbox
    assert language_of(message) == expected
    # The links lead to the page with the menu in the same language.
    html = message.alternatives[0].content
    assert f"http://testserver{place}" in html
    assert html.count("http://testserver/") == html.count(f"http://testserver{place}")


def test_the_link_opens_the_page_of_the_registration(client, event):
    registration = EventRegistrationFactory(
        event=event, user=None, email="ada@example.org", language="de"
    )

    address = guests.guest_url(registration, full=True)

    assert address.startswith("http://testserver/de/it/raduno/registration/")
    assert '<html lang="de"' in client.get(address).content.decode()


def test_it_still_opens_after_the_event_is_translated(client, event):
    registration = EventRegistrationFactory(
        event=event, user=None, email="ada@example.org", language="de"
    )
    german = translate(event, "de")
    german.slug = "treffen"
    german.save_revision().publish()

    response = client.get(guests.guest_url(registration, full=True), follow=True)

    assert response.status_code == 200
    assert response.redirect_chain[0][0].startswith("/de/treffen/registration/")


def test_the_address_of_the_first_email_is_the_one_of_the_others(
    client, event, mailoutbox, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        registration = register(client, event, "/de/it/raduno/register/")

    (message,) = mailoutbox
    assert language_of(message) == "de"
    assert guests.guest_url(registration, full=True) in message.alternatives[0].content
