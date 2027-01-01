"""
The payments of a period, for the accountant of the club: one row for each movement of money.

It reads only the book, see ledger.py, and leaves out what was paid with the test keys. What the
club gave back is below zero, in the month when it did, so the amounts of a file add up, and so
do two files for two periods.
"""

from collections import defaultdict
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.events.models import MoneyMovement

COLUMNS = (
    gettext_lazy("Day"),
    gettext_lazy("Site"),
    gettext_lazy("Event"),
    gettext_lazy("Day of the event"),
    gettext_lazy("Name"),
    gettext_lazy("Membership card number"),
    gettext_lazy("Movement"),
    gettext_lazy("Amount"),
    gettext_lazy("Payment provider"),
    gettext_lazy("Payment ID"),
    gettext_lazy("Payment reference"),
    gettext_lazy("Written down on"),
    gettext_lazy("Notes"),
)


def movements_between(first, last):
    """The real money that arrived or went back in these days, oldest first."""
    return list(_rows_between(first, last).filter(is_test=False))


def tests_between(first, last):
    """How many payments with the test keys would be in the file, if they were real."""
    tests = _rows_between(first, last).filter(is_test=True)
    return tests.order_by().values("provider", "session_id").distinct().count()


def _rows_between(first, last):
    return MoneyMovement.objects.filter(moved_at__date__range=(first, last))


def rows_for_the_file(movements):
    """A row for each movement and then the total, for each site too if there are more."""
    totals = defaultdict(Decimal)
    for movement in movements:
        totals[movement.site_name] += movement.amount
    rows = [_row(movement) for movement in movements]
    if len(totals) > 1:
        rows += [_total(amount, name) for name, amount in sorted(totals.items())]
    return [*rows, _total(sum(totals.values()))]


def _row(movement):
    provider = movement.provider
    return [
        timezone.localdate(movement.moved_at),
        movement.site_name,
        movement.event_title,
        movement.event_day,
        movement.person,
        movement.member_number,
        str(movement.get_kind_display()),
        movement.amount,
        str(movement.get_provider_display()) if provider else _("Paid outside the site"),
        movement.payment_id,
        movement.transfer_reference,
        timezone.localdate(movement.written_at),
        "" if movement.day_is_known else _("Older payment: the day is not sure."),
    ]


def _total(amount, site_name=""):
    return ["", site_name, "", None, "", "", _("Total"), amount, "", "", "", None, ""]
