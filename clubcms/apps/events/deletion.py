"""
What staff read before they delete the page of an event: its registrations go with it.

The pages of the events for which the club has money are not deleted at all: see
``keep_event_with_money`` in ``wagtail_hooks``.
"""

from django.utils.translation import ngettext

from apps.events import ledger
from apps.events.models import MoneyMovement


def warning_before_deleting(pages):
    """
    How many registrations go with these pages and those below them, in all the languages that
    go, or "" if none does. Only numbers: who deletes pages may not read who registered.
    """
    registrations = ledger.leaving_with(pages)
    count = registrations.count()
    if not count:
        return ""
    warning = ngettext(
        "This also deletes %(count)s registration. You cannot get it back.",
        "This also deletes %(count)s registrations. You cannot get them back.",
        count,
    ) % {"count": count}
    # What is left here was given back, or the page would stay.
    movements = MoneyMovement.objects.filter(registration__in=registrations, is_test=False)
    paid = movements.values("registration").distinct().count()
    if paid:
        money = ngettext(
            "%(count)s registration had a payment, since given back or corrected. The amounts "
            "stay in the register of the movements of money, without the name of the person.",
            "%(count)s registrations had a payment, since given back or corrected. The amounts "
            "stay in the register of the movements of money, without the names of the people.",
            paid,
        ) % {"count": paid}
        warning = f"{warning} {money}"
    return warning
