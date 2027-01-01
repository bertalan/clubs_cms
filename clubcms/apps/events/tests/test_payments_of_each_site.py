"""
Two sites in one installation, each with its own accounts at Stripe and PayPal.

The site is the one of the event. Nobody can pay with the account of a site for an event of
the other one, and no money is lost if the two do not match.
"""

import hashlib
import hmac
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ
from wagtail.models import Page, Site

from apps.events.guests import guest_url, offer_transfer
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import ask_paypal_again, close_stripe_checkout, payment_details
from apps.events.transfers import give_missing_deadlines
from apps.events.utils import events_area_url
from apps.factories import EventPageFactory, EventRegistrationFactory
from apps.website.models import PaymentSettings, SiteSettings
from apps.website.models.pages import EventsAreaPage

pytestmark = pytest.mark.django_db

DAY = timedelta(days=1)
WEBHOOK = "events:stripe_webhook"


@pytest.fixture(autouse=True)
def main(events_area_page, payment_settings):
    """The settings of the main site."""
    Site.objects.update(hostname="testserver", port=80)
    return payment_settings


@pytest.fixture(autouse=True)
def second(main):
    """The settings of another site, with its own events area."""
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=Page(title="Second club", slug="second-club"))
    site = Site.objects.create(
        hostname="second.example", port=80, root_page=home, site_name="Second club"
    )
    Site.clear_site_root_paths_cache()
    home.add_child(instance=EventsAreaPage(title="Your events", slug="your-events"))
    return PaymentSettings.objects.create(
        site=site,
        stripe_test_enabled=True,
        stripe_test_public_key="pk_second",
        stripe_test_secret_key="sk_second",
        stripe_test_webhook_secret="whsec_second",
        paypal_test_enabled=True,
        paypal_test_client_id="paypal_second",
        paypal_test_secret="secret_second",
        bank_transfer_enabled=True,
        bank_account_holder="Second club",
        bank_iban="DE89370400440532013000",
        bank_transfer_expiry_days=2,
    )


def to_pay(payment_settings, **fields):
    """A registration for an event of the site with these settings."""
    values = {
        "payment_amount": 50,
        "payment_expires_at": timezone.now() + 5 * DAY,
        **fields,
    }
    event = EventPageFactory(
        title="Winter ride", base_fee=50, parent=payment_settings.site.root_page
    )
    return EventRegistrationFactory(event=event, **values)


def stored(registration):
    return EventRegistration.objects.get(pk=registration.pk)


def says_paid(
    client,
    registration,
    secret,
    host="testserver",
    session_id="cs_1",
    paid_at=None,
    **metadata,
):
    """Stripe signs with this secret that the session is paid."""
    metadata = {
        "registration_id": str(registration.pk),
        "event_id": str(registration.event_id),
        "event": "Winter ride",
        **metadata,
    }
    body = json.dumps(
        {
            "id": "evt_1",
            "object": "event",
            "created": int((paid_at or timezone.now()).timestamp()),
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": session_id,
                    "object": "checkout.session",
                    "payment_intent": "pi_1",
                    "payment_status": "paid",
                    "amount_total": 5000,
                    "metadata": metadata,
                }
            },
        }
    )
    now = int(time.time())
    signature = hmac.new(secret.encode(), f"{now}.{body}".encode(), hashlib.sha256).hexdigest()
    return client.post(
        reverse(WEBHOOK),
        data=body,
        content_type="application/json",
        headers={"stripe-signature": f"t={now},v1={signature}", "host": host},
    ).status_code


# ---------------------------------------------------------------------------
# The webhook of Stripe
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["testserver", "second.example"])
def test_each_site_hears_about_its_own_payments(client, main, second, host):
    """The address is one for all the sites, so the one of before works too."""
    for payment_settings, secret in [(main, "whsec_test_xxx"), (second, "whsec_second")]:
        registration = to_pay(payment_settings)
        site_id = str(payment_settings.site_id)

        status = says_paid(
            client, registration, secret, host, session_id=f"cs_{site_id}", site_id=site_id
        )

        assert status == 200
        assert stored(registration).payment_status == "paid"
        assert stored(registration).paid_amount == 50
    assert not LatePayment.objects.exists()


@pytest.mark.parametrize("secret", ["whsec_wrong", "", "whsec_test_xx"])
def test_a_secret_of_nobody_is_refused(client, second, secret):
    """An empty one too: a site without Stripe must not open the door."""
    second.stripe_test_webhook_secret = ""
    second.save()
    registration = to_pay(second)

    assert says_paid(client, registration, secret) == 400

    assert stored(registration).payment_status == "pending"
    assert not LatePayment.objects.exists()


@pytest.mark.parametrize("says_its_own_site", [True, False])
def test_a_site_cannot_pay_for_the_event_of_another(client, main, second, says_its_own_site):
    """Who manages the account of the second site chooses what the message says."""
    registration = to_pay(main)
    metadata = {"site_id": str(second.site_id)} if says_its_own_site else {}

    assert says_paid(client, registration, "whsec_second", **metadata) == 200

    assert stored(registration).payment_status == "pending"
    late = LatePayment.objects.get()
    assert (late.reason, late.registration, late.amount) == ("unknown", None, 50)
    assert late.site == second.site
    assert late.event_title == "Winter ride"


def test_the_session_of_a_registration_is_not_enough(client, main, second):
    """The number of a session is in the address of a page, so it is not a secret."""
    registration = to_pay(main, payment_provider="stripe", payment_session_id="cs_1")

    says_paid(client, registration, "whsec_second", registration_id="", event_id="")

    assert stored(registration).payment_status == "pending"


def test_two_sites_with_one_account_write_down_a_payment_once(client, main, second):
    """Stripe tells each webhook of the account: this one belongs to the second site."""
    registration = to_pay(second)
    site_id = str(second.site_id)

    # Stripe tries again later: by then the second site has written it down.
    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 503
    assert stored(registration).payment_status == "pending"

    assert says_paid(client, registration, "whsec_second", site_id=site_id) == 200
    assert stored(registration).payment_status == "paid"
    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 200
    assert not LatePayment.objects.exists()
    assert MoneyMovement.objects.count() == 1


def test_a_site_that_does_not_hear_from_stripe_loses_no_payment(client, main, second):
    """The account is shared, and the secret of the second site is an old one."""
    second.stripe_test_webhook_secret = "whsec_old"
    second.save()
    registration = to_pay(second)
    site_id = str(second.site_id)

    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 503
    assert stored(registration).payment_status == "pending"

    second.stripe_test_webhook_secret = main.stripe_test_webhook_secret
    second.save()
    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 200
    assert stored(registration).payment_status == "paid"


def test_staff_hear_about_it_if_the_other_site_does_not(client, main, second):
    """After a day. The account of the main site still cannot pay the registration."""
    registration = to_pay(second)
    about = {"site_id": str(second.site_id), "paid_at": timezone.now() - 2 * DAY}

    for _message in range(2):
        assert says_paid(client, registration, "whsec_test_xxx", **about) == 200

    late = LatePayment.objects.get()
    assert (late.reason, late.site, late.registration) == ("unknown", main.site, None)
    assert stored(registration).payment_status == "pending"

    assert says_paid(client, registration, "whsec_second", **about) == 200
    assert stored(registration).payment_status == "paid"
    assert not LatePayment.objects.exists()
    row = MoneyMovement.objects.get()
    assert (row.registration, row.amount) == (registration, 50)
    assert row.site == second.site


def test_a_payment_that_staff_wrote_with_its_id_is_known(client, main, second):
    registration = to_pay(
        second, payment_status="paid", payment_provider="stripe", payment_id="pi_1"
    )
    site_id = str(second.site_id)

    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 200
    assert MoneyMovement.objects.count() == 1


@pytest.mark.parametrize("site_id", ["999999", "somewhere"])
def test_stripe_does_not_repeat_what_is_of_no_site_here(client, main, second, site_id):
    """Another program can share the account, or the site is gone."""
    registration = to_pay(second)

    assert says_paid(client, registration, "whsec_test_xxx", site_id=site_id) == 200
    assert stored(registration).payment_status == "pending"


def test_two_sites_with_one_webhook(client, main, second):
    second.stripe_test_webhook_secret = main.stripe_test_webhook_secret
    second.save()

    for number, payment_settings in enumerate([main, second]):
        registration = to_pay(payment_settings)
        site_id = str(payment_settings.site_id)

        says_paid(
            client, registration, "whsec_test_xxx", session_id=f"cs_{number}", site_id=site_id
        )

        assert stored(registration).payment_status == "paid"
    assert not LatePayment.objects.exists()


def test_a_payment_in_progress_counts_after_stripe_is_switched_off(client, second):
    second.stripe_test_enabled = False
    second.save()
    registration = to_pay(second)

    says_paid(client, registration, "whsec_second", site_id=str(second.site_id))

    assert stored(registration).payment_status == "paid"


# ---------------------------------------------------------------------------
# The questions to Stripe
# ---------------------------------------------------------------------------


@pytest.fixture()
def keys(stripe_session):
    """The key of each question to Stripe, in order."""
    used = []

    def answer(*args, **kwargs):
        used.append(stripe.api_key)
        return stripe_session

    stripe_session.create.side_effect = stripe_session.retrieve.side_effect = answer
    with patch("stripe.checkout.Session.expire", side_effect=answer):
        yield used


@pytest.mark.parametrize("host", ["testserver", "second.example"])
def test_a_member_pays_into_the_account_of_the_site_of_the_event(
    client, second, keys, stripe_session, host
):
    """Also from the events area of the main site. Then the person goes back where it began."""
    registration = to_pay(second)
    client.force_login(registration.user)
    site = Site.objects.get(hostname=host)
    page = events_area_url("payment_choice", args=[registration.pk], site=site)
    assert page.startswith(f"http://{host}/")

    answer = client.post(page, {"provider": "stripe"}, headers={"host": host})

    assert answer.url == "https://stripe.test/pay"
    assert keys == ["sk_second"]
    asked = stripe_session.create.call_args.kwargs
    assert asked["metadata"]["site_id"] == str(second.site_id)
    assert asked["success_url"].startswith(f"http://{host}/")
    assert asked["cancel_url"].startswith(f"http://{host}/")


def test_a_guest_pays_into_the_account_of_the_site_of_the_event(second, keys):
    registration = to_pay(second, user=None, email="guest@example.org", first_name="Ada")

    Client().post(
        guest_url(registration), {"provider": "stripe"}, headers={"host": "second.example"}
    )

    assert keys == ["sk_second"]


def test_who_comes_back_and_the_hourly_job_ask_with_the_key_of_the_site(
    client, main, second, keys, stripe_session, hourly_job
):
    stripe_session.payment_status = "paid"
    page_open = {"payment_provider": "stripe", "payment_expires_at": timezone.now() + DAY}
    comes_back = to_pay(second, payment_session_id="cs_1", **page_open)
    client.force_login(comes_back.user)
    address = events_area_url("payment_success", args=[comes_back.pk], site=second.site)

    client.get(address, headers={"host": "second.example"})

    assert keys == ["sk_second"]
    assert stored(comes_back).payment_status == "paid"

    keys.clear()
    stripe_session.retrieve.reset_mock()
    stripe_session.payment_status = "unpaid"
    for session_id, payment_settings in [("cs_main", main), ("cs_second", second)]:
        to_pay(payment_settings, payment_session_id=session_id, **page_open)
    hourly_job()
    asked = [call.args[0] for call in stripe_session.retrieve.call_args_list]
    assert dict(zip(asked, keys, strict=True)) == {
        "cs_main": "sk_test_xxx",
        "cs_second": "sk_second",
    }


def test_the_open_page_is_closed_with_the_key_that_opened_it(main, second, keys, worker):
    for number, payment_settings in enumerate([main, second]):
        registration = to_pay(
            payment_settings, payment_provider="stripe", payment_session_id=f"cs_{number}"
        )
        says_paid(
            Client(),
            registration,
            payment_settings.stripe_webhook_secret,
            session_id=f"cs_other_{number}",
            site_id=str(payment_settings.site_id),
        )
    assert keys == []

    worker()

    assert keys == ["sk_test_xxx", "sk_second"]


def test_a_page_that_stays_open_is_closed_later_with_the_same_key(second, keys, stripe_session):
    error = stripe.InvalidRequestError("A payment is in progress", "id")
    with (
        patch("stripe.checkout.Session.expire", side_effect=error),
        patch("apps.events.payment.schedule") as later,
    ):
        close_stripe_checkout("cs_1", site_pk=second.site_id)

    assert keys == ["sk_second"]
    assert later.call_args.kwargs["site_pk"] == second.site_id


def test_a_job_from_before_asks_for_the_main_site(keys):
    """It is in the queue while the site is updated, and has only the session."""
    close_stripe_checkout("cs_1")

    assert keys == ["sk_test_xxx"]


def test_a_job_for_a_site_that_is_gone_does_nothing(second, keys):
    Site.objects.filter(pk=second.site_id).delete()

    close_stripe_checkout("cs_1", site_pk=second.site_id)

    assert keys == []


# ---------------------------------------------------------------------------
# PayPal
# ---------------------------------------------------------------------------


def test_paypal_opens_and_takes_the_money_with_one_account(client, second, paypal):
    registration = to_pay(second)
    client.force_login(registration.user)
    on_main = {"host": "testserver"}
    main_site = Site.objects.get(is_default_site=True)

    client.post(
        events_area_url("payment_choice", args=[registration.pk], site=main_site),
        {"provider": "paypal"},
        headers=on_main,
    )
    paypal.capture = "COMPLETED"
    back = client.get(
        reverse("events:paypal_return", args=[registration.pk]), headers=on_main
    )

    assert paypal.accounts == ["paypal_second", "paypal_second"]
    assert stored(registration).payment_status == "paid"
    assert back.url.startswith("http://testserver/")


def test_a_guest_gives_the_money_to_the_site_of_the_event(second, paypal):
    registration = to_pay(
        second,
        user=None,
        email="guest@example.org",
        first_name="Ada",
        payment_provider="paypal",
        payment_session_id="ORDER-1",
    )
    paypal.capture = "COMPLETED"

    Client().get(
        guest_url(registration, page="guest_paypal_return"), headers={"host": "second.example"}
    )

    assert paypal.accounts == ["paypal_second"]
    assert stored(registration).payment_status == "paid"


@pytest.mark.parametrize("deleted", [True, False])
def test_a_payment_in_doubt_stays_with_its_account(client, second, paypal, hourly_job, deleted):
    """Without the registration, nothing else tells whose order it is."""
    registration = to_pay(second, payment_provider="paypal", payment_session_id="ORDER-1")
    client.force_login(registration.user)
    client.get(reverse("events:paypal_return", args=[registration.pk]))
    late = LatePayment.objects.get()
    assert (late.reason, late.site) == ("unverified", second.site)
    if deleted:
        registration.delete()
    paypal.accounts.clear()
    paypal.capture = paypal.order = "COMPLETED"

    hourly_job()

    assert paypal.accounts == ["paypal_second"]
    if deleted:
        assert LatePayment.objects.get().site == second.site
    else:
        assert stored(registration).payment_status == "paid"


def test_a_doubt_from_before_has_the_site_of_its_registration(main, second, paypal):
    paypal.order = "APPROVED"
    for payment_settings in (main, second):
        registration = to_pay(payment_settings)
        late = LatePayment.objects.create(
            provider="paypal",
            session_id=f"ORDER-{registration.pk}",
            registration=registration,
            reason="unverified",
        )
        ask_paypal_again(late)
        registration.delete()
        late.refresh_from_db()
        ask_paypal_again(late)

    assert paypal.accounts == [
        "paypal_test_id", "paypal_test_id", "paypal_second", "paypal_test_id"
    ]


# ---------------------------------------------------------------------------
# What the site says and when
# ---------------------------------------------------------------------------


def test_each_site_gives_its_own_deadline(main, second):
    of_main, of_second = (
        to_pay(payment_settings, payment_expires_at=None) for payment_settings in (main, second)
    )

    give_missing_deadlines()

    now = timezone.now()
    assert stored(of_main).payment_expires_at - now > 4 * DAY
    assert DAY < stored(of_second).payment_expires_at - now < 3 * DAY


def test_a_site_without_ways_to_pay_gives_no_deadline(main, second):
    PaymentSettings.objects.filter(pk=main.pk).update(
        stripe_test_enabled=False, paypal_test_enabled=False, bank_transfer_enabled=False
    )
    of_main, of_second = (
        to_pay(payment_settings, payment_expires_at=None) for payment_settings in (main, second)
    )

    give_missing_deadlines()

    assert stored(of_main).payment_expires_at is None
    assert stored(of_second).payment_expires_at


def test_the_transfer_goes_to_the_account_of_the_site_of_the_event(client, second):
    registration = to_pay(second)
    client.force_login(registration.user)
    main_site = Site.objects.get(is_default_site=True)

    page = client.post(
        events_area_url("payment_choice", args=[registration.pk], site=main_site),
        {"provider": "bank_transfer"},
        follow=True,
    ).text

    assert "DE89 3704 0044 0532 0130 00" in page
    assert "IT60" not in page


def test_a_guest_gets_the_transfer_if_their_site_has_nothing_else(main, second):
    PaymentSettings.objects.filter(pk=second.pk).update(
        stripe_test_enabled=False, paypal_test_enabled=False
    )
    of_main, of_second = (
        to_pay(payment_settings, user=None, email="guest@example.org", first_name="Ada")
        for payment_settings in (main, second)
    )

    for registration in (of_main, of_second):
        offer_transfer(registration)

    assert not stored(of_main).payment_reference
    assert stored(of_second).payment_reference


def test_the_menu_opens_the_events_area_of_the_same_site(client, second):
    registration = to_pay(second)
    client.force_login(registration.user)

    page = client.get(registration.event.url, headers={"host": "second.example"}).text

    assert "http://second.example/en/your-events/my-registrations/" in page
    assert "http://testserver/en/events-area/my-registrations/" not in page


def test_a_site_without_an_events_area_uses_the_other(second):
    EventsAreaPage.objects.in_site(second.site).delete()

    address = events_area_url("my_registrations", site=second.site)

    assert address == "http://testserver/en/events-area/my-registrations/"


def test_the_confirmation_has_the_name_of_the_club_of_the_event(second):
    SiteSettings.objects.create(site=second.site, site_name="Second club")
    registration = to_pay(second, payment_status="paid", payment_provider="stripe")

    assert ("Club", "Second club") in payment_details(registration)


def test_nothing_is_asked_while_the_registration_is_locked(second):
    """Closing a page is a job: the lock of the payment does not wait for Stripe."""
    registration = to_pay(second, payment_provider="stripe", payment_session_id="cs_1")
    with patch("apps.events.payment.stripe", SimpleNamespace()):  # any question fails
        says_paid(
            Client(),
            registration,
            "whsec_second",
            session_id="cs_2",
            site_id=str(second.site_id),
        )

    assert stored(registration).payment_status == "paid"
    jobs = [job.task for job in OrmQ.objects.all() if "close_stripe" in job.task["func"]]
    assert [(job["args"], job["kwargs"]) for job in jobs] == [
        (("cs_1",), {"site_pk": second.site_id})
    ]
