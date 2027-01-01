"""
The book of the money: what the club received for its events and what it gave back.

One row of ``MoneyMovement`` for each movement, written in the same transaction as the change
that it tells about. Who calls holds the lock on the registration.

- The money that a provider reports is here from when it arrives, also if no registration
  waits for it and staff still have to decide. It has the session of the provider, so the same
  message twice is one row.
- The money that staff mark as paid by hand has no session, and is what the price was then.
- Giving money back is a row below zero, on its own day.

The money of a row never changes. If staff correct a payment, one row takes the old movement
back and another one writes the right one. This is simpler than a change with a history: the
rows are the history, and the file that the accountant has already got stays true. A payment
that never arrived is taken back today, not in the month when it was written by mistake. Only
a wrong day, provider or reference is taken back on the day where it was.

Two things are filled in or emptied in a row that is there: the ID of the payment, when the
provider tells it later, and the name of the person, see ``forget``.
"""

import logging
from datetime import datetime, time
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.events.models import MoneyMovement
from apps.events.utils import person_of, site_of

logger = logging.getLogger(__name__)

ONLINE = ("stripe", "paypal")
PAID = ("paid", "refunded")
FACTS = [
    "site",
    "site_name",
    "provider",
    "session_id",
    "payment_id",
    "transfer_reference",
    "event_title",
    "event_day",
    "person",
    "registration",
    "day_is_known",
]


class Staff:
    """For ``person_of``: the name that staff read in the list of the registrations."""

    is_staff = True


# ---------------------------------------------------------------------------
# What the club has
# ---------------------------------------------------------------------------


def rows_of(registration):
    """The movements of the payment that the registration has now, not of earlier ones."""
    by_hand = MoneyMovement.objects.filter(registration=registration.pk, session_id="")
    # A provider writes the amount too. What staff mark as paid is other money, also if the
    # order of the provider is still in the registration.
    if (
        registration.payment_provider in ONLINE
        and registration.payment_session_id
        and (registration.paid_amount is not None or not by_hand.exists())
    ):
        return _of_session(registration.payment_provider, registration.payment_session_id)
    return by_hand


def _of_session(provider, session_id):
    return MoneyMovement.objects.filter(provider=provider, session_id=session_id)


def has_session(provider, session_id):
    """Whether somebody has written down the money of this page of the provider."""
    return _of_session(provider, session_id).exists()


def _latest(rows):
    """The one written last: its day can be an earlier one."""
    return rows.order_by("pk").last()


def held(rows):
    return rows.order_by().aggregate(total=Sum("amount"))["total"] or Decimal(0)


def held_for(registration):
    """What the club has received for a registration and not given back."""
    return held(rows_of(registration)) if registration.pk else Decimal(0)


# ---------------------------------------------------------------------------
# Money that a provider reports
# ---------------------------------------------------------------------------


def provider_received(
    provider, session_id, payment_id, amount, *, registration=None, event_title="", site=None
):
    """A provider has taken this money. Nothing new if the row is there already."""
    if amount is None and registration:
        amount = registration.payment_amount
    with transaction.atomic():
        rows = _of_session(provider, session_id)
        last = _latest(rows)
        if last is None:
            if not amount:
                logger.error("No amount for the payment %s %s", provider, session_id)
                return
            # The site of the event, if one is known: sites can share an account.
            facts = (
                _facts_of(registration)
                if registration
                else {"event_title": event_title, **_site(site)}
            )
            facts |= {"provider": provider, "payment_id": payment_id, "transfer_reference": ""}
            # Two messages at the same moment, without a registration to wait for.
            MoneyMovement.objects.get_or_create(
                provider=provider,
                session_id=session_id,
                kind="received",
                defaults={**facts, "amount": amount, "moved_at": timezone.now()},
            )
            return

        present = held(rows)
        if last.kind == "correction" and present == 0:
            # Staff had taken it back by mistake.
            _copy(last, "correction", amount or abs(last.amount), payment_id=payment_id)
        elif payment_id and not last.payment_id:
            # Staff had seen it there before the provider told the ID and the right amount.
            rows.filter(payment_id="").update(payment_id=payment_id)
            if amount and present > 0 and amount != present:
                _copy(last, "correction", amount - present, payment_id=payment_id)


def given_back(late):
    """Staff have refunded a payment of the list: see ``payment.decide``."""
    by_hand = MoneyMovement.objects.filter(session_id="")
    rows = MoneyMovement.objects.none()
    if late.provider in ONLINE and late.session_id:
        rows = _of_session(late.provider, late.session_id)
    if not rows.exists() and late.registration_id:
        rows = by_hand.filter(registration=late.registration_id)
    elif not rows.exists() and late.payment_id:
        # The registration is gone. Each has its own reference for a transfer.
        rows = by_hand.filter(
            Q(transfer_reference=late.payment_id) | Q(payment_id=late.payment_id)
        )
    if rows.exists():
        _refund(rows)
    elif late.amount:
        # Cash for a registration that is gone: nothing tells which row it was.
        MoneyMovement.objects.create(
            kind="refunded",
            amount=-late.amount,
            moved_at=timezone.now(),
            provider=late.provider,
            payment_id=late.payment_id,
            event_title=late.event_title,
            **_site(late.site),
        )


# ---------------------------------------------------------------------------
# What staff say by hand
# ---------------------------------------------------------------------------


def marked_as_received(registration):
    """Staff received the price outside the site, or saw it at the bank."""
    if registration.payment_amount > 0 and registration.payment_provider != "free":
        MoneyMovement.objects.create(
            kind="received",
            amount=registration.payment_amount,
            moved_at=_moment(registration.paid_on),
            **_facts_of(registration),
        )


def start_a_new_payment(registration):
    """What a provider wrote about an earlier payment, now refunded, is not about the next."""
    if registration.paid_amount is not None:
        registration.paid_amount = None
        registration.payment_id = ""


def staff_changed(before, after):
    """
    Write down what staff changed with the form, before it is saved.

    ``before`` is what is stored. ``after`` can change too: the next payment must not have the
    day or the ID of the one before. For a new registration ``before`` is None and no row is
    written: the caller does it with ``marked_as_received`` when the registration is stored.
    """
    was = before.payment_status if before else ""
    now = after.payment_status
    if now == "paid" and was != "paid":
        if was == "refunded" and _is_same_payment(before, after):
            # It was not refunded.
            _undo(rows_of(before), "refunded")
            after.refunded_on = None
        else:
            _paid_by_hand(before, after)
    elif was == "paid" and now == "refunded":
        _refund(rows_of(before), _moment(after.refunded_on))
    elif was == "paid" and now != "paid":
        # It never arrived.
        rows = rows_of(before)
        _take_back(_latest(rows), held(rows))
    elif was == now == "paid":
        _put_right(before, after)
    elif was == now == "refunded" and after.refunded_on not in (None, before.refunded_on):
        refund = _latest(rows_of(before).filter(amount__lt=0))
        if refund:
            _move(refund, moved_at=_moment(after.refunded_on), day_is_known=True)
    elif was == "refunded":
        # The person pays again: the old page of the provider says for ever that it is paid.
        _forget_the_old_payment(before, after)


def _is_same_payment(before, after):
    names = ["payment_provider", "payment_id", "payment_session_id", "payment_amount"]
    return rows_of(before).exists() and all(
        getattr(before, name) == getattr(after, name) for name in names
    )


def _paid_by_hand(before, after):
    if before and before.payment_status == "refunded":
        _forget_the_old_payment(before, after)
        if after.paid_on == before.paid_on:
            after.paid_on = timezone.localdate()
        after.refunded_on = None
    else:
        start_a_new_payment(after)
    if before and before.payment_provider == after.payment_provider == "free":
        # It was free before staff wrote a price. Who chooses it now gives the place for free.
        after.payment_provider = "" if after.payment_amount > 0 else "free"
    if after.pk:
        marked_as_received(after)


def _forget_the_old_payment(before, after):
    after.paid_amount = None
    for name in ("payment_id", "payment_session_id"):
        if getattr(after, name) == getattr(before, name):
            setattr(after, name, "")


def _put_right(before, after):
    """It is paid as before, but on another day, or in another way, or it was for free."""
    if before.payment_provider != after.payment_provider == "free":
        _take_back(_latest(rows_of(before)), held(rows_of(before)))
        return
    if before.payment_provider == "free" != after.payment_provider:
        marked_as_received(after)
        return
    rows = rows_of(before)
    last = _latest(rows.filter(amount__gt=0))
    if last is None or held(rows) <= 0:
        return
    wrong = {}
    if after.paid_on and after.paid_on != before.paid_on:
        wrong |= {"moved_at": _moment(after.paid_on), "day_is_known": True}
    facts = _facts_of(after)
    names = {
        "payment_provider": "provider",
        "payment_id": "payment_id",
        "payment_reference": "transfer_reference",
    }
    if last.session_id:
        names["payment_session_id"] = "session_id"
        online = after.payment_provider in ONLINE
        facts["session_id"] = after.payment_session_id if online else ""
    if any(getattr(before, name) != getattr(after, name) for name in names):
        wrong |= {name: facts[name] for name in names.values()}
    wrong = {name: value for name, value in wrong.items() if getattr(last, name) != value}
    if wrong.keys() == {"payment_id"} and not last.payment_id:
        rows.filter(payment_id="").update(**wrong)
    elif wrong:
        _move(last, **wrong)


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def _facts_of(registration):
    event = registration.event
    by_transfer = registration.payment_provider == "bank_transfer"
    return {
        "provider": registration.payment_provider,
        "payment_id": registration.payment_id,
        # Who pays by card can have asked for a transfer before.
        "transfer_reference": registration.payment_reference if by_transfer else "",
        "event_title": event.title[:255],
        "event_day": timezone.localdate(event.original.start_date),
        "person": person_of(registration, Staff)[:255],
        "registration": registration,
        **_site(site_of(event)),
    }


def _site(site):
    if site is None:
        return {}
    from apps.website.models.settings import club_name

    return {"site": site, "site_name": club_name(site=site)[:255]}


def _moment(day):
    """Now for today or without a day. For another day, its noon: nobody knows the hour."""
    if day is None or day == timezone.localdate():
        return timezone.now()
    return timezone.make_aware(datetime.combine(day, time(12)))


def _copy(row, kind, amount, **changes):
    values = {name: getattr(row, name) for name in FACTS}
    values |= {"moved_at": timezone.now(), **changes}
    return MoneyMovement.objects.create(kind=kind, amount=amount, **values)


def _refund(rows, moment=None):
    """Only what is still there: staff can say it in the form and then in the list too."""
    present, last = held(rows), _latest(rows)
    if present > 0:
        _copy(last, "refunded", -present, moved_at=moment or timezone.now(), day_is_known=True)


def _take_back(row, amount):
    if row and amount > 0:
        _copy(row, "correction", -amount, day_is_known=True)


def _undo(rows, kind):
    row = _latest(rows.filter(kind=kind))
    if row:
        _copy(row, "correction", -row.amount, day_is_known=True)


def _move(row, **right):
    """The same money, on another day or in another way."""
    _copy(row, "correction", -row.amount, moved_at=row.moved_at)
    _copy(row, "correction", row.amount, **{"moved_at": row.moved_at, **right})


def forget(registrations):
    """Nobody reads any more in the book who it was. The money stays."""
    MoneyMovement.objects.filter(registration__in=registrations).exclude(person="").update(
        person=""
    )
