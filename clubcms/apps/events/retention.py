"""
What stays of the registrations when an event is over.

The notes go in the first night: they are for the organisers, and can say something about
health. ``PEOPLE_MONTHS`` after the event go the guests without an account, and what a member
wrote about who came along: names of the extra people, name and contacts of the passenger. The
accounts of the club need the payments, so those rows stay, without the person. So do the rows
in the book of the money, see ledger.py.

The registrations of somebody with an account go with the account: see
apps/members/retention.py, which uses ``forget_people`` too.
"""

import logging
from datetime import datetime, time

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.retention import add_months, forget_titles
from apps.events import ledger
from apps.events.models import EventRegistration

logger = logging.getLogger(__name__)

PEOPLE_MONTHS = 12
BATCH = 200

PASSENGER_FIELDS = [
    "passenger_first_name",
    "passenger_last_name",
    "passenger_email",
    "passenger_phone",
    "passenger_emergency_contact",
]
COMPANION_FIELDS = ["guest_names", *PASSENGER_FIELDS]
PERSON_FIELDS = [
    "email",
    "first_name",
    "last_name",
    "notes",
    *COMPANION_FIELDS,
]
# A registration with a price stays also if nobody paid it.
FOR_THE_ACCOUNTS = Q(payment_amount__gt=0) | ~Q(payment_id="")
WITHOUT_A_PERSON = Q(passenger_member=None, **dict.fromkeys(PERSON_FIELDS, ""))


def clean_past_registrations():
    """Runs every day, see apps/core/schedules.py."""
    today = timezone.localdate()
    # An update sends no message to the person.
    notes = _over_before(today).exclude(notes="").update(notes="")

    old = _over_before(add_months(today, -PEOPLE_MONTHS))
    # Only what was written by hand: a link to a member goes with that account. The number of
    # people is in other fields.
    empty = dict.fromkeys(COMPANION_FIELDS, "")
    companions = old.exclude(user=None).exclude(**empty).update(**empty)

    guests = 0
    left = old.filter(user=None).exclude(FOR_THE_ACCOUNTS & WITHOUT_A_PERSON)
    while pks := list(left.values_list("pk", flat=True)[:BATCH]):
        with transaction.atomic():
            forget_people(EventRegistration.objects.filter(pk__in=pks))
        guests += len(pks)

    logger.info(
        "Past registrations: %s notes and %s companions emptied, %s guests deleted",
        notes,
        companions,
        guests,
    )
    return {"notes": notes, "guests": guests, "companions": companions}


def _over_before(day):
    """The registrations to the events that were over when this day began."""
    midnight = timezone.make_aware(datetime.combine(day, time.min))
    going_on = EventRegistration.objects.ending_since(midnight)
    return EventRegistration.objects.exclude(pk__in=going_on.values("pk"))


def forget_people(registrations):
    """
    Delete registrations, or empty the person in those that the accounts need.

    An update sends no email and frees no place at the event.
    """
    rows = EventRegistration.objects.filter(
        pk__in=list(registrations.values_list("pk", flat=True))
    )
    forget_titles(rows)
    ledger.forget(rows)
    rows.exclude(FOR_THE_ACCOUNTS).delete()
    rows.update(user=None, passenger_member=None, **dict.fromkeys(PERSON_FIELDS, ""))
