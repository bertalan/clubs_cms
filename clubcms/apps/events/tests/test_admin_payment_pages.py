"""The two payment pages of the admin: their name at the top, and room on a phone."""

from decimal import Decimal

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.events.models import LatePayment
from apps.factories import ClubUserFactory, EventRegistrationFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture()
def registration(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return EventRegistrationFactory()


def read(client, name, *args):
    response = client.get(reverse(name, args=args))
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def test_each_page_says_its_name_at_the_top(client, registration):
    """Wagtail shows the last step of the way there: with "Home" only, it says "Home"."""
    late = read(client, "events_late_payments")
    decision = read(client, "events_transfer_decision", registration.pk)

    steps = [page.select("[data-w-breadcrumbs] li")[-1].get_text(strip=True) for page in (late, decision)]
    assert steps == ["Payments to check", "Check the payment"]


@pytest.mark.by_hand
def test_the_buttons_of_a_payment_can_be_reached_on_a_phone(client, registration):
    """The admin cuts what is wider than the window, and the buttons are at the end."""
    LatePayment.objects.create(
        provider="stripe", session_id="cs_1", amount=Decimal("25"), reason="paid", registration=registration,
    )
    page = read(client, "events_late_payments")

    assert page.select_one("table.listing button[value=refunded]")
    assert "overflow-x: auto" in page.select_one("table.listing").parent["style"]
