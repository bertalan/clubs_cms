"""
The book of the money: what the club received for its events and what it gave back.

One row of ``MoneyMovement`` for each movement, written in the same transaction as the change
that it tells about. Who calls holds the lock on the registration.

- The money that a provider reports has the session of the provider, so the same message twice
  is one row. It is here from when it arrives, also if staff still have to decide. Only a refund
  balances it: if staff change the state of a registration, the money is still there.
- The money that staff mark as paid by hand has no session. It is what was missing up to the
  price then. Staff can take it back, because they wrote it.
- Giving money back is a row below zero, on its own day.
- A payment made with the test keys of a provider is here too, with ``is_test``, and goes on as a
  real one: staff refund it in the same way. But it is no money. It never fills the price when
  staff say that somebody has paid, and as soon as there is real money it does not count.

The money of a row never changes. If staff correct a payment, one row takes the old movement
back and another one writes the right one. This is simpler than a change with a history: the
rows are the history, and the file that the accountant has already got stays true. What staff
take back or write again is written today. Only a wrong day, provider or reference is put right
on the day where it was.

Three things change in a row that is there: the ID of the payment, when the provider tells it
later, the name of the person with the number of the card, which follow the registration, and the
registration of money that nobody knew. The name goes with the data of the person, the number
stays.
"""

import logging
from datetime import datetime, time
from decimal import Decimal

from django.db import transaction
from django.db.models import OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.utils import person_of, site_of

logger = logging.getLogger(__name__)

ONLINE = ("stripe", "paypal")
PAID = ("paid", "refunded")
BY_HAND = ("", "")
# Why staff decide about money that is not the payment of its registration.
OTHERS = ["paid", "too_little"]
FACTS = [
    "site",
    "site_name",
    "provider",
    "session_id",
    "payment_id",
    "transfer_reference",
    "is_test",
    "event_title",
    "event_day",
    "person",
    "member_number",
    "registration",
    "day_is_known",
    "is_about_a_refund",
]


class Staff:
    """For ``person_of``: the name that staff read in the list of the registrations."""

    is_staff = True


# ---------------------------------------------------------------------------
# What the club has
# ---------------------------------------------------------------------------


def _of_session(provider, session_id):
    return MoneyMovement.objects.filter(provider=provider, session_id=session_id)


def is_written(provider, session_id, payment_id=""):
    """Whether this payment is in the book, also if staff wrote its ID by hand."""
    same = Q(session_id=session_id)
    if payment_id:
        same |= Q(payment_id=payment_id)
    return MoneyMovement.objects.filter(same, provider=provider).exists()


def _rows_of(registration):
    return MoneyMovement.objects.filter(registration=registration.pk)


def held(rows):
    return rows.order_by().aggregate(total=Sum("amount"))["total"] or Decimal(0)


def held_for(registration):
    """
    What the club has received for a registration and not given back. Without real money, what
    was paid with the test keys.
    """
    if not registration.pk:
        return Decimal(0)
    return real_money_of(registration) or held(_rows_of(registration))


def real_money_of(registration):
    return held(_rows_of(registration).filter(is_test=False))


def leaving_with(pages):
    """
    The registrations that go if these pages and those below them are deleted. A language that
    stays keeps the registrations of the event: see ``leave_to_other_languages``.
    """
    from apps.website.models import EventDetailPage

    leaving = set()
    for page in pages:
        below = EventDetailPage.objects.descendant_of(page, inclusive=True)
        leaving.update(below.values_list("pk", flat=True))
    staying = EventDetailPage.objects.exclude(pk__in=leaving).values("translation_key")
    return EventRegistration.objects.filter(event__in=leaving).exclude(
        event__translation_key__in=staying
    )


def events_with_money(pages):
    """
    The pages whose registrations would go with them, and for which the club has real money.
    Runs in a transaction: a payment that arrives now waits for its end.
    """
    from apps.website.models import EventDetailPage

    registrations = list(
        leaving_with(pages).select_for_update(of=("self",)).values_list("pk", flat=True)
    )
    with_money = (
        MoneyMovement.objects.filter(registration__in=registrations, is_test=False)
        .order_by()
        .values("registration")
        .annotate(total=Sum("amount"))
        .filter(total__gt=0)
        .values("registration")
    )
    return EventDetailPage.objects.filter(registrations__in=with_money).distinct()


def rest_of(registration):
    """What is missing up to the price if the club has a part of it, or None."""
    part = real_money_of(registration)
    return registration.payment_amount - part if 0 < part < registration.payment_amount else None


def has_a_test(registration):
    """Whether a payment with the test keys is there and nobody has given it back."""
    return held(_rows_of(registration).filter(is_test=True)) > 0


def own_money_of(registration):
    """Like ``held_for``, without what staff decide about in the list of the payments."""
    return sum(map(_sum, _payments_of(registration).values()), Decimal(0))


def key_of(payment):
    """Which payment it is: the same for a row of the book and for a payment of the list."""
    by_a_provider = payment.provider in ONLINE and payment.session_id
    return (payment.provider, payment.session_id) if by_a_provider else BY_HAND


def payments_there(registration):
    """Each payment that the club still has, with the values of a ``LatePayment``."""
    found = []
    for rows in _payments_of(registration).values():
        last = rows[-1]
        if _sum(rows) > 0:
            found.append(
                {
                    "provider": last.provider,
                    "session_id": last.session_id,
                    "payment_id": last.payment_id or last.transfer_reference,
                    "amount": _sum(rows),
                    "is_test": last.is_test,
                    "paid_on": _latest_day(rows, refund=False) if last.day_is_known else None,
                }
            )
    return found


def name_what_is_left(registration):
    """
    The payment of a registration went back. If the club has another one of it, a paid
    registration is about that one now, and the caller saves it. Returns False if not.
    """
    there = []
    for undecided in (False, True):
        payments = _payments_of(registration, undecided=undecided).values()
        there = there or [rows for rows in payments if _sum(rows) > 0 and not rows[-1].is_test]
    if not there or registration.payment_status != "paid":
        return bool(there)
    last = there[-1][-1]
    registration.payment_provider = last.provider
    registration.payment_session_id = last.session_id
    registration.payment_id = last.payment_id
    registration.paid_amount = _sum(there[-1]) if last.session_id else None
    registration.paid_on = _latest_day(there[-1], refund=False)
    return True


def _payments_of(registration, *, undecided=False):
    """
    The rows of each payment of a registration, oldest first, with the provider and its session
    as the key. What staff wrote by hand is one payment.

    Without a second payment or one that was too little, until staff keep it.
    """
    others = registration.late_payments.filter(reason__in=OTHERS).exclude(decision="kept")
    others = set() if undecided else set(others.values_list("provider", "session_id"))
    payments = {}
    for row in _rows_of(registration).order_by("pk"):
        key = key_of(row)
        if key not in others:
            payments.setdefault(key, []).append(row)
    return payments


def _by_a_provider(registration, payments):
    """Of these, the card or PayPal payment that the registration names, or the last one."""
    online = {key[1]: rows for key, rows in payments.items() if key != BY_HAND}
    return online.get(registration.payment_session_id) or next(reversed(online.values()), None)


def _sum(rows):
    return sum((row.amount for row in rows), Decimal(0))


# ---------------------------------------------------------------------------
# Money that a provider reports
# ---------------------------------------------------------------------------


def provider_received(
    provider,
    session_id,
    payment_id,
    amount,
    *,
    registration=None,
    event_title="",
    site=None,
    is_test=False,
):
    """
    A provider has taken this money. Nothing new if the row is there already.

    Returns "new", "known", or "given_back" for a payment that the club has refunded: the
    provider says for ever that it was paid.
    """
    if amount is None and registration:
        amount = registration.payment_amount
    with transaction.atomic():
        rows = _of_session(provider, session_id)
        last = rows.order_by("pk").last()
        if last is None:
            if not amount:
                logger.error("No amount for the payment %s %s", provider, session_id)
                return "new"
            # The site of the event, if one is known: sites can share an account.
            facts = (
                _facts_of(registration)
                if registration
                else {"event_title": event_title, **_site(site)}
            )
            facts |= {"provider": provider, "payment_id": payment_id, "transfer_reference": ""}
            facts["is_test"] = is_test
            # Two messages at the same moment, without a registration to wait for.
            _row, is_new = MoneyMovement.objects.get_or_create(
                provider=provider,
                session_id=session_id,
                kind="received",
                defaults={**facts, "amount": amount, "moved_at": timezone.now()},
            )
            return "new" if is_new else "known"

        present = held(rows)
        if registration and last.registration_id is None:
            # Nobody knew whose money it was.
            facts = _facts_of(registration)
            names = ["registration", "person", "member_number", "event_title", "event_day"]
            names += ["site", "site_name"]
            rows.update(**{name: facts[name] for name in names})
            last.refresh_from_db()
        if payment_id and not last.payment_id:
            # Staff had seen it there before the provider told the ID and the right amount.
            rows.filter(payment_id="").update(payment_id=payment_id)
            if amount and present > 0 and amount != present:
                right = {"payment_id": payment_id, "is_about_a_refund": False}
                _copy(last, "correction", amount - present, **right)
        return "known" if present > 0 else "given_back"


def keep_what_is_left(registration):
    """
    Before the registration is deleted. Afterwards nothing tells which cash was its own, so the
    question to staff about it says what the club still has.
    """
    left = max(_sum(_payments_of(registration).get(BY_HAND, [])), Decimal(0))
    for late in registration.late_payments.waiting().filter(reason="cancelled"):
        if key_of(late) == BY_HAND:
            late.amount = left
            late.save(update_fields=["amount"])


def given_back(late):
    """Staff have refunded this payment of the list, and no other: see ``payment.decide``."""
    if key_of(late) != BY_HAND:
        # What was not in the book cannot go back.
        _refund(list(_of_session(late.provider, late.session_id).order_by("pk")))
        return
    if late.registration:
        _refund(_payments_of(late.registration).get(BY_HAND, []))
        return
    # The registration is gone, and this was left of the payment: see keep_what_is_left.
    left = late.amount or Decimal(0)
    rows = MoneyMovement.objects.none()
    if late.payment_id:
        number = Q(transfer_reference=late.payment_id) | Q(payment_id=late.payment_id)
        rows = MoneyMovement.objects.filter(number, session_id="", registration=None)
    if rows:
        # Two people can have paid with one transfer.
        _refund(list(rows.order_by("pk")), most=left)
    elif left > 0:
        # Cash: nothing tells which row it was.
        MoneyMovement.objects.create(
            kind="refunded",
            is_about_a_refund=True,
            amount=-left,
            moved_at=timezone.now(),
            provider=late.provider,
            payment_id=late.payment_id,
            event_title=late.event_title,
            **_site(late.site),
        )


# ---------------------------------------------------------------------------
# What staff say by hand
# ---------------------------------------------------------------------------


def marked_as_received(registration, amount=None):
    """Staff received this outside the site, or saw it at the bank. By default the price."""
    amount = registration.payment_amount if amount is None else amount
    if amount <= 0 or registration.payment_provider == "free":
        return
    by_hand = [row for row in _rows_of(registration) if not row.session_id]
    day = registration.paid_on
    if _sum(_on(by_hand, day)) > 0:
        day = None  # It is there on that day, and was taken back later: so it comes back today.
    facts = _facts_by_hand(registration)
    MoneyMovement.objects.create(kind="received", amount=amount, moved_at=_moment(day), **facts)


def paid_by_hand(registration):
    """
    Staff say that the price is paid: write what is missing. The caller saves the registration.

    Money of a provider is the payment that the registration had before, so it has its ID again.
    Returns what was written.
    """
    missing = Decimal(0)
    if registration.payment_provider != "free":
        missing = max(registration.payment_amount - real_money_of(registration), missing)
        if missing or own_money_of(registration) <= 0:
            # It counts for the price, also if it is only a part of it: nothing to give back.
            others = registration.late_payments.waiting().filter(reason__in=OTHERS)
            others.update(decision="kept", decided_at=timezone.now())
    marked_as_received(registration, missing)

    payments = {
        key: rows
        for key, rows in _payments_of(registration).items()
        if _sum(rows) > 0 and not rows[-1].is_test
    }
    online = _by_a_provider(registration, payments)
    if not online:
        if registration.paid_amount is not None:
            # What a provider wrote about an earlier payment is not about this one.
            registration.paid_amount = None
            registration.payment_id = ""
        return missing
    registration.payment_session_id = online[-1].session_id
    registration.payment_id = online[-1].payment_id
    registration.paid_amount = _sum(online)
    if not missing:
        registration.payment_provider = online[-1].provider
        arrived = _latest_day(online, refund=False)
        if registration.paid_on in (None, timezone.localdate()):
            registration.paid_on = arrived
        elif registration.paid_on != arrived:
            day = {"moved_at": _moment(registration.paid_on), "day_is_known": True}
            _move(_on(online, arrived), **day)
    return missing


def staff_changed(before, after):
    """
    Write down what staff changed with the form, before it is saved.

    ``before`` is what is stored. ``after`` can change too: the next payment must not have the
    day or the ID of the one before, and money of a provider keeps its provider and its ID.
    Returns what was written because staff say that the price is paid, or None.
    """
    was, now = before.payment_status, after.payment_status
    had = _who(before)
    who = {name: value for name, value in _who(after).items() if value != had[name]}
    if who:
        _rows_of(before).update(**who)

    gets_a_price = (
        before.payment_provider == after.payment_provider == "free"
        and before.payment_amount == 0 < after.payment_amount
    )
    if gets_a_price:
        after.payment_provider = ""  # It was free because there was no price.

    if now == "refunded" or was == now == "paid":
        _keep_what_the_provider_said(before, after)
    if now == "paid" and was == "refunded":
        return _paid_after_a_refund(before, after)
    if now == "paid" and was == "paid":
        if before.payment_provider != after.payment_provider == "free":
            _take_back(before)
        elif gets_a_price:
            pass  # A price is no money.
        elif before.payment_provider == "free" != after.payment_provider:
            if after.paid_on == before.paid_on:
                after.paid_on = timezone.localdate()
            return paid_by_hand(after)
        else:
            _put_right(before, after)
    elif now == "paid":
        return paid_by_hand(after)
    elif now == "refunded":
        _put_right(before, after)
        if was != "refunded":
            for rows in _payments_of(before).values():
                _refund(rows, _moment(after.refunded_on))
        elif after.refunded_on and after.refunded_on != before.refunded_on:
            for rows in _current(before).values():
                wrong = _on(rows, _latest_day(rows, refund=True), refund=True)
                _move(wrong, moved_at=_moment(after.refunded_on), day_is_known=True)
    elif was == "paid":
        _take_back(before)
    elif was == "refunded":
        # The person pays again.
        _forget_the_old_payment(before, after)
    return None


def _paid_after_a_refund(before, after):
    names = ["payment_provider", "payment_id", "payment_session_id", "payment_amount"]
    is_the_same = all(getattr(before, name) == getattr(after, name) for name in names)
    after.refunded_on = None
    if is_the_same and _current(before):
        if before.paid_on is None and after.paid_on == timezone.localdate():
            after.paid_on = None  # The form wrote it. Nobody knows the day.
        _put_right(before, after)
        _undo_the_refund(before)
        return None
    _forget_the_old_payment(before, after)
    if after.paid_on == before.paid_on:
        after.paid_on = timezone.localdate()
    return paid_by_hand(after)


def _keep_what_the_provider_said(before, after):
    """A card payment does not become a transfer: if it went back, that is a refund."""
    payments = _current(before)
    rows = _by_a_provider(before, payments)
    if not rows or before.payment_provider == "free":
        return
    if BY_HAND in payments and before.payment_session_id != rows[-1].session_id:
        return  # It is about a transfer or cash.
    after.payment_session_id = rows[-1].session_id
    if BY_HAND not in payments:
        after.payment_provider = rows[-1].provider
    number = rows[-1].payment_id
    if number:
        after.payment_id = number
    elif after.payment_id:
        same = _of_session(rows[-1].provider, rows[-1].session_id)
        same.filter(payment_id="").update(payment_id=after.payment_id)


def _forget_the_old_payment(before, after):
    """The book has it. The next one is another payment."""
    after.paid_amount = None
    for name in ("payment_id", "payment_session_id"):
        if getattr(after, name) == getattr(before, name):
            setattr(after, name, "")


def _put_right(before, after):
    """The same money, but it came on another day, or in another way."""
    payments = _current(before)
    day = {}
    if after.paid_on and after.paid_on != before.paid_on:
        day = {"moved_at": _moment(after.paid_on), "day_is_known": True}
    by_hand = payments.get(BY_HAND)
    if not by_hand:
        # Another payment that staff have kept came on a day of its own.
        rows = _by_a_provider(before, payments)
        if rows and before.payment_provider != "free":
            _move(_on(rows, _latest_day(rows, refund=False)), **day)
        return

    wrong = {}
    names = ["payment_provider", "payment_id", "payment_reference"]
    if after.payment_provider != "free" and any(
        getattr(before, name) != getattr(after, name) for name in names
    ):
        facts = _facts_by_hand(after)
        names = ["provider", "payment_id", "transfer_reference"]
        wrong = {name: facts[name] for name in names if getattr(by_hand[-1], name) != facts[name]}
    if wrong.keys() == {"payment_id"} and not by_hand[-1].payment_id:
        # It was missing, so nothing was wrong.
        _rows_of(before).filter(session_id="", payment_id="").update(**wrong)
        wrong = {}
    _move(_on(by_hand, _latest_day(by_hand, refund=False)), **wrong, **day)
    if wrong and before.payment_status == "refunded":
        _move(_on(by_hand, _latest_day(by_hand, refund=True), refund=True), **wrong)


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def _current(registration):
    """The payments that the registration has now: what is there, or what was given back last."""
    payments = _payments_of(registration)
    if registration.payment_status != "refunded":
        return {key: rows for key, rows in payments.items() if _sum(rows) > 0}
    days = [registration.refunded_on]
    if not registration.refunded_on:
        days = [_latest_day(rows, refund=True) for rows in payments.values()]
    for day in filter(None, days):
        found = {
            key: rows for key, rows in payments.items() if _sum(_on(rows, day, refund=True)) < 0
        }
        if found:
            return found
    return {}


def _facts_by_hand(registration):
    """Staff leave the provider and the ID of a card payment, and the rest came in cash."""
    facts = _facts_of(registration)
    online = list(_rows_of(registration).exclude(session_id=""))
    if any(row.payment_id == facts["payment_id"] for row in online):
        facts["payment_id"] = ""
    if any(row.provider == facts["provider"] for row in online) and not facts["payment_id"]:
        facts["provider"] = ""
    return facts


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
        "registration": registration,
        **_who(registration),
        **_site(site_of(event)),
    }


def _who(registration):
    number = registration.user.card_number if registration.user else ""
    return {"person": person_of(registration, Staff)[:255], "member_number": number or ""}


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


def _on(rows, day, refund=False):
    """The rows of this day that are about the money that arrived, or about the one given back."""
    return [
        row
        for row in rows
        if row.is_about_a_refund == refund and timezone.localdate(row.moved_at) == day
    ]


def _latest_day(rows, *, refund):
    """The last day when money arrived, or went back, without what was taken back that day."""
    sign = -1 if refund else 1
    days = {timezone.localdate(row.moved_at) for row in rows}
    return max((day for day in days if _sum(_on(rows, day, refund)) * sign > 0), default=None)


def _copy(row, kind, amount, **changes):
    values = {name: getattr(row, name) for name in FACTS}
    values |= {"moved_at": timezone.now(), **changes}
    return MoneyMovement.objects.create(kind=kind, amount=amount, **values)


def _refund(rows, moment=None, most=None):
    """Only what is still there: staff can say it in the form and then in the list too."""
    present = _sum(rows) if most is None else min(_sum(rows), most)
    if present <= 0:
        return Decimal(0)
    _copy(
        rows[-1],
        "refunded",
        -present,
        moved_at=moment or timezone.now(),
        day_is_known=True,
        is_about_a_refund=True,
    )
    return present


def _undo_the_refund(registration):
    """The money is back today, not in the month of the refund."""
    for rows in _current(registration).values():
        refunded = _on(rows, _latest_day(rows, refund=True), refund=True)
        _copy(refunded[-1], "correction", -_sum(refunded), day_is_known=True)


def _take_back(registration):
    """What staff wrote by hand never arrived, or is for free now."""
    rows = _payments_of(registration).get(BY_HAND, [])
    if _sum(rows) > 0:
        changes = {"day_is_known": True, "is_about_a_refund": False}
        _copy(rows[-1], "correction", -_sum(rows), **changes)


def _move(rows, **right):
    """The same money of one day, on another day or in another way."""
    amount = _sum(rows)
    if rows and amount and right:
        row = rows[-1]
        _copy(row, "correction", -amount, moved_at=row.moved_at)
        _copy(row, "correction", amount, **{"moved_at": row.moved_at, **right})


def forget(registrations):
    """
    Nobody reads any more in the book who it was. The money stays, with the number of the card.

    Who got the number after the payment would have none there, so it is written now.
    """
    rows = MoneyMovement.objects.filter(registration__in=registrations)
    users = EventRegistration.objects.filter(pk=OuterRef("registration"))
    rows.filter(member_number="").update(
        member_number=Coalesce(Subquery(users.values("user__card_number")), Value(""))
    )
    rows.exclude(person="").update(person="")
