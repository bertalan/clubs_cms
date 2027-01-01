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
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.payment import decide, record_payment
from apps.factories import EventPageFactory, EventRegistrationFactory

pytestmark = pytest.mark.django_db

CARD = 50


class Truth:
    def __init__(self):
        self.status, self.price, self.is_free = "pending", 50, False
        self.cash = 0
        self.cards = {}
        self.asked = []  # what staff have to decide about in the list, oldest first
        self.kept = set()
        self.given_back = {}  # by the last refund

    @property
    def total(self):
        return self.cash + sum(self.cards.values())

    @property
    def own_cards(self):
        return {key: money for key, money in self.cards.items() if money and key not in self.asked}

    def _add_what_is_missing(self):
        missing = 0 if self.is_free else max(0, self.price - self.total)
        if self.is_free:
            self.is_free = not self.own_cards
            return
        if not missing and not self.cash and not self.own_cards:
            self.kept |= set(self.asked)
            self.asked = []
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
        is_new = key not in self.cards
        self.cards.setdefault(key, CARD)
        if not self.cards[key] or (self.status != "pending" and not is_new):
            return
        if self.status == "pending" and self.price <= CARD:
            self.status, self.is_free = "paid", False
            self.asked = [other for other in self.asked if other != key]
        elif key not in self.asked and key not in self.kept:
            self.asked.append(key)

    def card_1(self):
        self.card("cs_1")

    def card_2(self):
        self.card("cs_2")

    # What staff decide in the list

    def give_back(self):
        if self.asked:
            self.cards[self.asked.pop(0)] = 0

    def keep(self):
        if self.asked:
            key = self.asked.pop(0)
            self.kept.add(key)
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

    def do(self, step):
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
            number = step[-1]
            record_payment(
                "stripe", f"cs_{number}", f"pi_{number}", registration_pk=self.pk, amount=CARD
            )
        else:
            late = LatePayment.objects.waiting().order_by("pk").first()
            if late:
                decide(late.pk, "refunded" if step == "give_back" else "kept")

    def months(self):
        months = Counter()
        for row in MoneyMovement.objects.all():
            months[timezone.localdate(row.moved_at).strftime("%Y-%m")] += row.amount
        return {month: amount for month, amount in months.items() if amount}

    def by_hand(self):
        return sum(row.amount for row in MoneyMovement.objects.filter(session_id=""))


@pytest.fixture()
def clock(monkeypatch):
    clock = SimpleNamespace(now=datetime(2026, 1, 15, 12, tzinfo=UTC))
    monkeypatch.setattr("django.utils.timezone.now", lambda: clock.now)
    for name in ("tell_payment_arrived", "report_to_staff", "_tell_to_pay_again"):
        monkeypatch.setattr(f"apps.events.payment.{name}", lambda *args, **kwargs: None)
    return clock


def take(site, truth, step, before):
    """One step, a month after the last one."""
    site.clock.now += timedelta(days=31)
    past = site.months()
    truth.too_little = set(
        LatePayment.objects.filter(reason="too_little").values_list("session_id", flat=True)
    )
    site.do(step)
    getattr(truth, step)()

    path, order = [*before, step], " ".join([*before, step])
    now = site.months()
    this_month = timezone.localdate().strftime("%Y-%m")
    if "day" not in path:
        assert {month: now.get(month) for month in past} == past, order
        assert set(now) - set(past) <= {this_month}, order
    assert (sum(now.values()), site.by_hand()) == (truth.total, truth.cash), order
    stored = EventRegistration.objects.get(pk=site.pk)
    assert stored.payment_status == truth.status, order
    if truth.status == "paid" and truth.own_cards and not truth.cash and not truth.is_free:
        assert stored.payment_id, order  # never forgotten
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


@pytest.mark.parametrize("seed", range(60))
def test_long_orders_with_the_providers_and_the_list(clock, seed):
    chance = random.Random(seed)
    site, truth, path = Site(clock), Truth(), []
    for _step in range(12):
        steps = [*FORM, "card_1", "card_1", "card_2", "give_back", "keep"]
        steps += ["day", "day"] if seed % 3 == 0 else []
        path = take(site, truth, chance.choice(steps), path)
