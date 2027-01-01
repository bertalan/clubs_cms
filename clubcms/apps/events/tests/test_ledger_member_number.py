"""
The number of the membership card in the book of the money.

The accountant finds a payment of a deleted member in the register of the club by this number:
the name is gone, and the number stays.
"""

from datetime import timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone

from apps.events.models import EventRegistration, MoneyMovement
from apps.events.payment import decide, record_payment
from apps.events.retention import clean_past_registrations
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory
from apps.members.deletion import delete
from apps.members.models import ClubUser
from apps.members.retention import erase

pytestmark = pytest.mark.django_db

DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def shop(events_area_page, payment_settings):
    return payment_settings


@pytest.fixture()
def ada():
    return ClubUserFactory(first_name="Ada", last_name="Rossi", card_number="RC-2026-0042")


def paid(event=None, number=1, **fields):
    registration = EventRegistrationFactory(
        event=event or EventPageFactory(), **{"payment_amount": 50, **fields}
    )
    record_payment(
        "stripe", f"cs_{number}", f"pi_{number}", registration_pk=registration.pk, amount=50
    )
    return registration


def who():
    """The name and the number of each movement."""
    return list(MoneyMovement.objects.order_by("pk").values_list("person", "member_number"))


def test_each_movement_has_the_number(ada):
    paid(user=ada)
    paid(user=None, first_name="Bo", last_name="Li", email="bo@example.org", number=2)
    record_payment("stripe", "cs_3", "pi_3", amount=50)

    numbers = [number for _person, number in who()]
    assert numbers == ["RC-2026-0042", "", ""]


@pytest.mark.parametrize(
    "goes",
    [
        lambda ada: delete(ada.pk, by=ClubUserFactory(is_staff=True)),
        # The job of the night, which deletes who left the club.
        lambda ada: erase(ada),
        lambda ada: ada.delete(),
        lambda ada: EventRegistration.objects.get(user=ada).delete(),
    ],
    ids=["by the staff or the member", "by the job", "without the site", "only the registration"],
)
def test_the_number_stays_when_the_name_goes(ada, goes):
    paid(EventPageFactory(start_date=timezone.now() - 10 * DAY), user=ada)

    goes(ada)

    assert who() == [("", "RC-2026-0042")]


def test_who_gets_the_number_after_the_payment(ada):
    """They paid first and then joined the club: without the number nobody could find them."""
    new = ClubUserFactory()
    paid(user=new)
    ClubUser.objects.filter(pk=new.pk).update(card_number="RC-2027-0001")

    erase(ClubUser.objects.get(pk=new.pk))

    assert who() == [("", "RC-2027-0001")]


def test_a_new_number_does_not_change_the_past(ada):
    paid(user=ada)
    ClubUser.objects.filter(pk=ada.pk).update(card_number="RC-2027-0009")

    erase(ClubUser.objects.get(pk=ada.pk))

    assert who() == [("", "RC-2026-0042")]


def test_the_refund_after_the_deletion_has_the_number_too(ada):
    paid(user=ada)
    registration = ada.event_registrations.get()
    record_payment("stripe", "cs_2", "pi_2", registration_pk=registration.pk, amount=50)
    late = registration.late_payments.get()
    erase(ada)

    assert decide(late.pk, "refunded")

    assert who() == [("", "RC-2026-0042")] * 3
    assert sum(MoneyMovement.objects.values_list("amount", flat=True)) == 50


def test_the_number_follows_the_registration_to_somebody_else(ada, client):
    """Staff had chosen the wrong person: the rows say who it is now."""
    registration = paid(user=ada)
    staff = ClubUserFactory(is_staff=True)
    staff.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_eventregistration"])
    )
    client.force_login(staff)
    bea = ClubUserFactory(first_name="Bea", last_name="Neri", card_number="RC-2026-0007")
    values = model_to_dict(EventRegistration.objects.get(pk=registration.pk))
    values = {name: "" if value is None else value for name, value in values.items()}

    def change(**fields):
        url = reverse("eventregistrations:edit", args=[registration.pk])
        response = client.post(url, {**values, **fields})
        assert response.status_code == 302, response.context["form"].errors
        return who()[0]

    assert change(user=bea.pk) == (bea.get_visible_name(viewer=staff), "RC-2026-0007")
    assert change(user="", first_name="Bo", email="bo@example.org") == ("Bo", "")


@pytest.mark.parametrize("ended, name", [(-360, "Bo Li"), (-370, "")])
def test_the_name_of_a_guest_goes_12_months_after_the_end_of_the_event(ended, name):
    """A long event: what counts is the day when it ended, not when it began or was paid."""
    now = timezone.now()
    event = EventPageFactory(start_date=now - 400 * DAY, end_date=now + ended * DAY)
    registration = paid(event, user=None, first_name="Bo", last_name="Li", email="bo@example.org")

    clean_past_registrations()

    assert who() == [(name, "")]
    assert EventRegistration.objects.get(pk=registration.pk).first_name == name[:2]


def test_the_migration_fills_the_rows_that_are_there(ada):
    paid(user=ada)
    paid(user=ClubUserFactory(card_number=None), number=2)
    paid(user=None, email="bo@example.org", number=3)
    gone = ClubUserFactory(card_number="RC-2026-0001")
    paid(user=gone, number=4)
    gone.delete()
    MoneyMovement.objects.update(member_number="")

    import_module("apps.events.migrations.0017_member_number_in_the_book").fill(apps, None)

    assert [number for _person, number in who()] == ["RC-2026-0042", "", "", ""]
