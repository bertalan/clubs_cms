"""
Whatever staff and the providers say, in any order, the book has the money that moved.

``Truth`` counts the money in the simplest way. After each step, a month later than the one
before, the book says the same and the months before have not changed.
"""

import random
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from django.db import transaction
from django.utils import timezone

from apps.events.admin import RegistrationForm
from apps.events.cancellations import cancel_registration
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import decide, record_payment
from apps.events.transfers import mark_payment_received
from apps.factories import EventPageFactory, EventRegistrationFactory

# "by_hand": the check after every test knows less about the money than ``Truth``.
pytestmark = [pytest.mark.django_db, pytest.mark.by_hand]

# What each payment of a provider is: who took it, its ID and how much.
CARDS = {
    "cs_1": ("stripe", "pi_1", 50),
    "cs_2": ("stripe", "pi_2", 50),
    "cs_3": ("paypal", "pi_3", 20),
}


class Truth:
    def __init__(self):
        self.status, self.price, self.is_free = "pending", 50, False
        self.is_cancelled = False
        self.cash = 0  # and what came by bank transfer
        self.cards = {}
        # What staff have to decide about in the list, oldest first. True: the registration has
        # another payment, or it was too little. False: the person cancelled.
        self.asked = {}
        self.decided = set()
        self.given_back = {}  # by the last refund

    @property
    def payments(self):
        money = {CARDS[key][:2]: amount for key, amount in self.cards.items()}
        return {key: amount for key, amount in {**money, "cash": self.cash}.items() if amount}

    @property
    def total(self):
        return self.cash + sum(self.cards.values())

    @property
    def own_cards(self):
        return {key: money for key, money in self.cards.items() if money and not self.asked.get(key)}

    def _add_what_is_missing(self):
        missing = 0 if self.is_free else max(0, self.price - self.total)
        if self.is_free:
            self.is_free = not self.own_cards
            return
        if not missing and not self.cash and not self.own_cards:
            self.decided |= {key for key, is_other in self.asked.items() if is_other}
            self.asked = {key: False for key, is_other in self.asked.items() if not is_other}
        self.cash += missing

    # What staff write in the form

    def paid(self):
        if self.status == "paid":
            return
        if self.status == "refunded" and self.given_back:
            self.cash += self.given_back.pop("cash", 0)
            self.cards |= self.given_back
        else:
            self._add_what_is_missing()
        self.status, self.given_back = "paid", {}

    def pending(self):
        if self.status == "paid":
            self.cash = 0
        self.status, self.given_back = "pending", {}

    def refunded(self):
        if self.status == "refunded":
            return
        self.given_back = self.own_cards | ({"cash": self.cash} if self.cash else {})
        self.cards |= dict.fromkeys(self.own_cards, 0)
        self.status, self.cash = "refunded", 0

    def free(self):
        money = self.given_back if self.status == "refunded" else self.own_cards
        only_by_card = money and not self.cash and "cash" not in money
        if self.status != "pending" and only_by_card:
            return  # refused
        self.is_free = True
        if self.status == "paid":
            self.cash = 0

    def transfer(self):
        was_free, self.is_free = self.is_free, False
        if self.status == "paid" and was_free:
            self._add_what_is_missing()

    def more(self):
        self.price = 80

    def less(self):
        self.price = 20

    def day(self):
        """The same money, in another month."""

    # What a provider says, as often as it likes

    def card(self, key):
        is_new, amount = key not in self.cards, CARDS[key][2]
        self.cards.setdefault(key, amount)
        if not self.cards[key] or (self.status != "pending" and not is_new):
            return
        is_enough = self.status == "pending" and self.price <= amount
        if is_enough:
            self.status, self.is_free = "paid", False
            self.asked.pop(key, None)
        if (not is_enough or self.is_cancelled) and key not in {*self.asked, *self.decided}:
            self.asked[key] = not is_enough

    def card_1(self):
        self.card("cs_1")

    def card_2(self):
        self.card("cs_2")

    def card_3(self):
        self.card("cs_3")

    # What the person does, and the bank

    def cancel(self):
        if not self.is_cancelled:
            own = [*self.own_cards, *(["cash"] if self.cash else [])]
            self.asked |= {key: False for key in own if key not in self.asked}
        self.is_cancelled = True

    def confirm(self):
        self.is_cancelled = False

    def bank(self):
        """The whole price arrives by transfer, and staff say so in the list."""
        if self.status != "pending" or self.is_cancelled:
            return
        others = {key: True for key in self.own_cards if key not in self.asked}
        self.asked |= others
        self.decided -= set(others)
        self.cash += self.price
        self.status, self.is_free = "paid", False

    # What staff decide in the list

    def give_back(self):
        if not self.asked:
            return
        key = next(iter(self.asked))
        is_other = self.asked.pop(key)
        self.decided.add(key)
        if key == "cash":
            money, self.cash = self.cash, 0
        else:
            money, self.cards[key] = self.cards[key], 0
        if key in self.too_little and self.status == "pending":
            return
        if (is_other and key != self.named) or self.total or self.status == "refunded":
            return
        self.status = "refunded"
        self.given_back = {key: money} if money and not is_other else {}

    def keep(self):
        if self.asked:
            key = next(iter(self.asked))
            self.asked.pop(key)
            self.decided.add(key)
            if self.status == "pending" and key in self.too_little:
                self.status, self.is_free = "paid", False


FORM = {
    "paid": {"payment_status": "paid"},
    "pending": {"payment_status": "pending"},
    "refunded": {"payment_status": "refunded"},
    "free": {"payment_provider": "free"},
    "transfer": {"payment_provider": "bank_transfer"},
    "more": {"payment_amount": 80},
    "less": {"payment_amount": 20},
}
DAY = {"day": {"paid_on": date(2025, 11, 30)}}


class Site:
    """The same steps in the site, as the form, the webhook and the list take them."""

    def __init__(self, clock):
        self.clock = clock
        self.pk = EventRegistrationFactory(event=EventPageFactory(base_fee=50), payment_amount=50).pk

    def do(self, step, first=None):
        changes = FORM | DAY
        if step in changes:
            stored, changed = (EventRegistration.objects.get(pk=self.pk) for _ in range(2))
            for name, value in changes[step].items():
                setattr(changed, name, value)
            form = RegistrationForm.__new__(RegistrationForm)
            form.instance = changed
            form.write_down_the_payment(stored)
            changed.save()
        elif step.startswith("card"):
            session_id = f"cs_{step[-1]}"
            provider, payment_id, amount = CARDS[session_id]
            record_payment(
                provider, session_id, payment_id, registration_pk=self.pk, amount=amount
            )
        elif step == "cancel":
            cancel_registration(self.pk, by_the_person=True)
        elif step == "confirm":
            EventRegistration.objects.filter(pk=self.pk).update(status="registered")
        elif step == "bank":
            to_pay = EventRegistration.objects.filter(pk=self.pk, payment_status="pending")
            if to_pay.exclude(status="cancelled").update(
                payment_provider="bank_transfer", payment_reference="EVT-1"
            ):
                assert mark_payment_received(self.pk)
        elif first:
            late = LatePayment.objects.waiting().get(session_id=first.replace("cash", ""))
            decide(late.pk, "refunded" if step == "give_back" else "kept")

    def months(self):
        months = Counter()
        for row in MoneyMovement.objects.all():
            months[timezone.localdate(row.moved_at).strftime("%Y-%m")] += row.amount
        return {month: amount for month, amount in months.items() if amount}

    def payments(self):
        """The money of each payment, by month."""
        payments = {}
        for row in MoneyMovement.objects.all():
            key = (row.provider, row.payment_id) if row.payment_id else "cash"
            month = timezone.localdate(row.moved_at).strftime("%Y-%m")
            payments.setdefault(key, Counter())[month] += row.amount
        return payments


@pytest.fixture()
def clock(monkeypatch):
    clock = SimpleNamespace(now=datetime(2026, 1, 15, 12, tzinfo=UTC))
    monkeypatch.setattr("django.utils.timezone.now", lambda: clock.now)
    for name in ("tell_payment_arrived", "report_to_staff", "_tell_to_pay_again"):
        for module in ("payment", "transfers", "cancellations"):
            place = f"apps.events.{module}.{name}"
            monkeypatch.setattr(place, lambda *args, **kwargs: None, raising=False)
    return clock


def take(site, truth, step, before):
    """One step, a month after the last one."""
    site.clock.now += timedelta(days=31)
    past, payments = site.months(), site.payments()
    was = EventRegistration.objects.get(pk=site.pk)
    truth.named = was.payment_id and was.payment_session_id
    truth.too_little = set(
        LatePayment.objects.filter(reason="too_little").values_list("session_id", flat=True)
    )
    site.do(step, next(iter(truth.asked), None))
    getattr(truth, step)()

    path, order = [*before, step], " ".join([*before, step])
    now = site.months()
    this_month = timezone.localdate().strftime("%Y-%m")
    if "day" not in path:
        assert {month: now.get(month) for month in past} == past, order
        assert set(now) - set(past) <= {this_month}, order
    there = {key: sum(months.values()) for key, months in site.payments().items()}
    assert {key: amount for key, amount in there.items() if amount} == truth.payments, order
    if step == "day" and was.payment_status == "paid":
        # Only the payment that the registration is about.
        own = "cash" if truth.cash else (was.payment_provider, was.payment_id)
        moved = {key for key, months in site.payments().items() if months != payments[key]}
        assert moved <= {own}, order
    waiting = LatePayment.objects.waiting().values_list("session_id", flat=True)
    assert sorted(waiting) == sorted(key.replace("cash", "") for key in truth.asked), order
    stored = EventRegistration.objects.get(pk=site.pk)
    assert stored.payment_status == truth.status, order
    if truth.status == "paid" and truth.own_cards and not truth.cash and not truth.is_free:
        assert stored.payment_id, order  # never forgotten
    if truth.status == "paid":
        assert truth.cards.get(stored.payment_session_id, 1), order  # not one that went back
    return path


def copy_of(truth):
    other = Truth()
    for name, value in vars(truth).items():
        setattr(other, name, value.copy() if hasattr(value, "copy") else value)
    return other


@pytest.mark.parametrize("start", [["card_1"], ["paid"], ["paid", "card_1"], ["more", "card_1"]])
def test_every_order_of_three_changes_in_the_form(clock, start):
    """343 orders, and each beginning only once."""
    site, truth = Site(clock), Truth()
    path = []
    for step in start:
        path = take(site, truth, step, path)
    orders = []

    def go_on(truth, path):
        if len(path) == len(start) + 3:
            orders.append(path)
            return
        for step in FORM:
            now, changed = clock.now, copy_of(truth)
            with transaction.atomic():
                go_on(changed, take(site, changed, step, path))
                transaction.set_rollback(True)
            clock.now = now

    go_on(truth, path)
    assert len(orders) == 343


@pytest.mark.parametrize(
    "order",
    [
        "card_1 card_2 cancel keep give_back",  # only the first goes back
        "card_1 card_2 cancel give_back give_back",
        "card_1 pending bank give_back",  # the whole transfer, and then the card goes back
        "card_3 bank keep",
        "card_1 card_2 keep day",  # only the first moves
        "card_1 pending cancel give_back",
        "paid card_1 keep cancel give_back give_back",
    ],
)
def test_each_payment_goes_its_own_way(clock, order):
    site, truth, path = Site(clock), Truth(), []
    for step in order.split():
        path = take(site, truth, step, path)


@pytest.mark.parametrize("seed", range(60))
def test_long_orders_with_the_providers_and_the_list(clock, seed):
    chance = random.Random(seed)
    site, truth, path = Site(clock), Truth(), []
    for _step in range(12):
        steps = [*FORM, "card_1", "card_1", "card_2", "card_3", "give_back", "keep"]
        steps += ["cancel", "confirm", "bank"]
        steps += ["day", "day"] if seed % 3 == 0 else []
        path = take(site, truth, chance.choice(steps), path)
