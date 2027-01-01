"""
Without the webhook secret Stripe cannot tell the site who paid.

The admin refuses to switch Stripe on without it. A site that already had it on keeps
working, and a notice asks for the secret.
"""

import re

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from wagtail.models import Site

from apps.core.tests.browser_page import BrowserPage
from apps.factories import ClubUserFactory
from apps.website.models import PaymentSettings

pytestmark = pytest.mark.django_db

REFUSED = "Stripe cannot be on without this secret"
NOTICE = "The webhook secret of Stripe is missing"


@pytest.fixture()
def staff(client):
    def sign_in(*permissions, **fields):
        user = ClubUserFactory(is_staff=True, **fields)
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=["access_admin", *permissions])
        )
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture()
def save(staff):
    """Sends the page of the settings as it is, with the changes of the person."""
    client = staff(is_superuser=True)
    address = reverse(
        "wagtailsettings:edit",
        args=["website", "paymentsettings", Site.objects.get(is_default_site=True).pk],
    )

    def send(off=(), **typed):
        page = client.get(address)
        form = page.context["form"]
        data = {
            name: value
            for name in form.fields
            if name not in off and (value := form[name].value()) not in (None, False)
        }
        data["bank_transfer_instructions"] = "null"  # an empty text of the editor
        for control in BrowserPage(page.text).controls:
            if control["type"] == "password":
                data[control["name"]] = ""  # a saved key stays
        return client.post(address, data | typed)

    return send


def stored():
    return PaymentSettings.objects.get()


def already_on(mode="test", **fields):
    """As an earlier version saved it."""
    values = {f"stripe_{mode}_enabled": True, f"stripe_{mode}_secret_key": "sk_1", **fields}
    site = Site.objects.get(is_default_site=True)
    return PaymentSettings.objects.create(site=site, payment_mode=mode, **values)


@pytest.mark.parametrize("mode", ["test", "live"])
def test_stripe_needs_the_secret(save, mode):
    values = {f"stripe_{mode}_enabled": "on", f"stripe_{mode}_secret_key": "sk_1"}

    response = save(**values)

    form = response.context["form"]
    assert list(form.errors) == [f"stripe_{mode}_webhook_secret"]
    assert REFUSED in response.text
    assert not getattr(stored(), f"stripe_{mode}_enabled")

    assert save(**values, **{f"stripe_{mode}_webhook_secret": "whsec_1"}).status_code == 302
    assert getattr(stored(), f"stripe_{mode}_enabled")
    # And the next save keeps it.
    assert save(bank_name="A bank").status_code == 302


def test_nobody_takes_the_secret_away(save):
    already_on(stripe_test_webhook_secret="whsec_1")

    assert REFUSED in save(**{"stripe_test_webhook_secret-remove": "on"}).text
    assert stored().stripe_test_webhook_secret == "whsec_1"

    removed = {"stripe_test_webhook_secret-remove": "on"}
    assert save(off=["stripe_test_enabled"], **removed).status_code == 302
    assert stored().stripe_test_webhook_secret == ""


def test_who_already_works_without_it_can_go_on(save):
    already_on()

    assert save(bank_name="A bank").status_code == 302

    assert stored().bank_name == "A bank"
    assert stored().stripe_enabled


def test_going_live_needs_it_too(save):
    """The switch was on, but nobody could use it."""
    already_on(stripe_live_enabled=True, stripe_live_secret_key="sk_live_1")

    assert REFUSED in save(payment_mode="live").text
    assert stored().payment_mode == "test"


def test_the_notice_asks_for_the_secret(staff):
    settings = already_on()
    client = staff(is_superuser=True)
    home = reverse("wagtailadmin_home")

    html = client.get(home).text
    assert NOTICE in html
    address = re.search(r'href="([^"]*/paymentsettings/[^"]*)"', html[html.index(NOTICE) :])[1]
    assert client.get(address).status_code == 200

    settings.stripe_test_webhook_secret = "whsec_1"
    settings.save()
    assert NOTICE not in client.get(home).text


@pytest.mark.parametrize("fields", [{"stripe_test_enabled": False}, {"payment_mode": "live"}])
def test_no_notice_if_nobody_pays_by_card(staff, fields):
    settings = already_on()
    PaymentSettings.objects.filter(pk=settings.pk).update(**fields)

    assert NOTICE not in staff(is_superuser=True).get(reverse("wagtailadmin_home")).text


def test_only_who_can_change_the_settings_sees_it(staff):
    already_on()
    home = reverse("wagtailadmin_home")

    assert NOTICE not in staff("change_eventregistration").get(home).text
    assert NOTICE in staff("change_paymentsettings").get(home).text
