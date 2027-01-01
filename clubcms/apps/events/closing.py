"""
Whether the site may close a registration that nobody paid in time.

Only when it is certain that the person was told until when to pay, could pay until then and has
paid nothing, and that nobody of the staff has settled the matter by hand. In every other case the
registration is marked as overdue and staff decide.

The hourly job, the pages, the messages and the admin all ask ``why_staff_decide``, so they all
say the same.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from apps.events.models import CheckoutFailure, EventRegistration, MoneyMovement
from apps.events.utils import site_of
from apps.notifications import services

# What staff read, by the reason. Who chose a bank transfer has a text of its own.
SENTENCES = {
    "": _("The person has paid nothing on the site."),
    "free": _("The place is for free, or the event has no price any more."),
    "money": _(
        "The site has some money written down for this registration, so perhaps only a part is "
        "missing."
    ),
    "changed": _(
        "This registration had been paid before, and then the payment was changed by hand: perhaps "
        "only a part is missing."
    ),
    "confirmed": _("The site does not cancel it, because the club has confirmed it by hand."),
    "start": _(
        "The person has paid nothing on the site. When an event has started, the site cancels "
        "nothing any more."
    ),
    "doubt": _("A payment of this person is still to be checked."),
    "closed": _(
        "Perhaps the person could not pay: the event is offline, or the site had no way to pay."
    ),
    "failed": _(
        "Perhaps the person could not pay: a page of Stripe or PayPal did not open, or it belongs "
        "to another account."
    ),
    "not_told": _("The site could not tell the person until when to pay."),
}

# A message that waited so long for a worker that stood still left too late.
IN_TIME = timedelta(hours=6)


def why_staff_decide(registration, *, once_told=False):
    """
    The reason, or "" if the site closes the registration when the time to pay is over.

    ``once_told`` is for the message that says until when to pay: it has not left yet.
    """
    from apps.events.payment import can_pay_until

    event = registration.event
    start, deadline = event.original.start_date, registration.payment_expires_at
    if registration.chose_transfer:
        return "transfer"  # It can be on its way.
    if registration.payment_provider == "free" or not event.has_price:
        return "free"
    if registration.real_amount > 0:
        return "money"
    # The book forgets the cash when staff set the payment back to pending, but not that it came.
    # A payment made with the test keys is no money, but the person got a confirmation of it.
    if registration.pk and MoneyMovement.objects.filter(registration=registration.pk).exists():
        return "changed"
    if registration.status == "confirmed":
        return "confirmed"
    # Then nobody could take the place any more, and the person may have paid there.
    if deadline is None or deadline >= start or start <= timezone.now():
        return "start"
    if registration.pk and registration.payment_question:
        return "doubt"
    if not can_pay_until(event, deadline):
        return "closed"
    # Who has not tried could not pay either, as long as the payments of the site do not work.
    if CheckoutFailure.objects.filter(
        Q(registration=registration.pk or 0) | Q(site=site_of(event), is_solved=False)
    ).exists():
        return "failed"
    if settings.DEMO_SITE or not (once_told or was_told(registration)):
        return "not_told"
    return ""


def closes_if_unpaid(event, deadline, user):
    """The same for who is about to register. A guest writes the address in the form."""
    registration = EventRegistration(
        event=event, user=user, payment_amount=1, payment_expires_at=deadline
    )
    return not why_staff_decide(
        registration, once_told=user is None or can_be_told(registration)
    )


def note_for_staff(registration):
    """Why an overdue registration waits for them, in one sentence."""
    if registration.payment_session_id and not registration.chose_transfer:
        # The site has asked before, and forgets what nobody can pay any more.
        return format_lazy(
            _(
                "{provider} does not tell the site if the person has paid. Look for the payment "
                "there before you decide."
            ),
            provider=registration.get_payment_provider_display(),
        )
    return SENTENCES.get(why_staff_decide(registration), SENTENCES[""])


# ---------------------------------------------------------------------------
# Was the person told?
# ---------------------------------------------------------------------------


def is_same_time(one, other):
    """The form of the admin has no seconds."""
    return None not in (one, other) and abs(one - other) < timedelta(minutes=1)


def can_be_told(registration):
    """Whether an email can arrive, and the person wants it. Nobody gets one against their will."""
    user = registration.user
    if settings.DEMO_SITE:
        return False
    if user is None:
        return bool(registration.email)
    return bool(user.email) and services.check_user_preference(
        user, "payment_instructions", "email"
    )


def remember_told(registration, notices=None):
    """
    A message with the deadline has left, or is one of the ``notices`` in the queue.

    It counts for this deadline only: after another one the person has to hear it again.
    """
    notice = None
    if notices is not None:
        notice = next((notice for notice in notices if notice.channel == "email"), None)
        if notice is None:
            return
    deadline = registration.payment_expires_at
    if deadline is None:
        return
    registration.told_expires_at, registration.told_with = deadline, notice
    EventRegistration.objects.filter(pk=registration.pk, payment_expires_at=deadline).update(
        told_expires_at=deadline, told_with=notice
    )


def _is_about_now(registration):
    """Whether the last message said the deadline that counts now."""
    return is_same_time(registration.told_expires_at, registration.payment_expires_at)


def was_told(registration):
    notice = registration.told_with
    return _is_about_now(registration) and (
        notice is None
        or (notice.status == "sent" and notice.sent_at - notice.created_at < IN_TIME)
    )


def is_set_by_staff(registration):
    """Whether staff have written another deadline after the last message."""
    return None not in (
        registration.told_expires_at,
        registration.payment_expires_at,
    ) and not _is_about_now(registration)


def is_to_tell(registration):
    """
    Whether the hourly job has to give the person the days to pay, or to say until when.

    ``without_a_word`` says for whom the days are all there is to do.
    """
    from apps.events.payment import payment_settings_of

    event = registration.event
    if (
        not registration.awaits_payment
        or registration.payment_status != "pending"
        or event.original.start_date <= timezone.now()
        # Then the page says not to pay: the days start with the answer.
        or registration.payment_question
        or not payment_settings_of(event).available_providers
    ):
        return False
    if registration.payment_expires_at is None:
        return True
    notice = registration.told_with
    in_the_queue = (
        _is_about_now(registration) and notice and notice.status in ("pending", "sending")
    )
    # Less than a day is too little to hear it and pay: then staff decide.
    needs = timedelta(days=1) if is_set_by_staff(registration) else timedelta(0)
    return (
        registration.payment_expires_at > timezone.now() + needs
        and not in_the_queue
        and not was_told(registration)
        and not without_a_word(registration)
    )


def without_a_word(registration):
    """Nobody can tell the person, or there is no reason to ask for the money now."""
    if not can_be_told(registration):
        return True
    why = why_staff_decide(registration, once_told=True)
    if why == "money":
        # Of who has paid a part the club wants the rest.
        return registration.real_amount >= registration.payment_amount
    return why not in ("", "changed")


# ---------------------------------------------------------------------------
# The event moves
# ---------------------------------------------------------------------------


def event_has_moved(event, before):
    """
    The days to pay were counted for the old start, ``before``.

    Without a deadline, the hourly job gives new days and tells the person. Who chose a bank
    transfer keeps the deadline: the person has it in writing and staff decide.
    """
    from apps.events.payment import last_moment_for_transfer

    now = timezone.now()
    if event.start_date <= now:
        return
    unpaid = (
        EventRegistration.objects.of_event(event)
        .holding_seats()
        .filter(payment_status="pending", payment_expires_at__isnull=False)
    )
    transfers = Q(payment_provider="bank_transfer") | ~Q(payment_reference="")
    with transaction.atomic():
        if event.start_date < before:
            # Staff have to hear about it while the event is still to come.
            unpaid.filter(transfers, payment_expires_at__gt=event.start_date).update(
                payment_expires_at=event.start_date
            )
            unpaid = unpaid.filter(payment_expires_at__gt=last_moment_for_transfer(event))
        unpaid.exclude(transfers).filter(payment_amount__gt=0).update(payment_expires_at=None)
