"""
Payment service layer for the events app.

Provides payment reference generation for bank transfers,
Stripe Checkout Session management, and PayPal Orders API
integration via httpx.
"""

import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q

import httpx

try:
    import stripe
except ImportError:
    stripe = None

from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override
from django_q.tasks import async_task, schedule
from wagtail.models import Site

from apps.events import ledger
from apps.events.closing import (
    can_pay_again,
    closes_if_unpaid,
    remember_told,
    why_staff_decide,
    working_providers,
)
from apps.events.models import CheckoutFailure, EventRegistration, LatePayment
from apps.events.signals import send_registration_email
from apps.events.utils import events_area_url, site_of, start_the_days
from apps.notifications import services
from apps.notifications.tasks import send_now
from apps.website.models.settings import club_name

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Money that has arrived
# ---------------------------------------------------------------------------


def record_payment(
    provider,
    session_id,
    payment_id,
    *,
    registration_pk=None,
    amount=None,
    event_title="",
    site=None,
    is_test=False,
):
    """
    Write down a payment that a provider has taken. The only way in for all of them.

    The registration that waits for it becomes paid, unless the money is less than the
    price. A payment never changes who has a place: if there is no place for it, or it is
    not enough, staff find it in a list and get a notice. The same payment can be reported
    more than once. ``site`` is the one whose account with the provider has the money.
    ``is_test`` is for its test keys: then no money has moved.
    """
    with transaction.atomic():
        registration = (
            EventRegistration.objects.select_for_update().filter(pk=registration_pk).first()
        )
        # The answer is here, so the question is over.
        LatePayment.objects.filter(
            provider=provider, session_id=session_id, reason="unverified"
        ).delete()
        # Staff can have said that it has arrived before the provider told its ID.
        details = {"payment_id": payment_id}
        if amount is not None:
            details["amount"] = amount
        if payment_id:
            LatePayment.objects.filter(
                provider=provider, session_id=session_id, payment_id=""
            ).update(**details)
        is_over = registration and registration.payment_status in ledger.PAID
        if is_over and payment_id and registration.payment_id == payment_id:
            return
        # Whatever becomes of it, the club has the money from now on.
        news = ledger.provider_received(
            provider,
            session_id,
            payment_id,
            amount,
            registration=registration,
            event_title=event_title[:255],
            site=site,
            is_test=is_test,
        )
        if news == "given_back":
            return
        if registration is None:
            reason = "unknown"
        elif is_over:
            if news == "known":
                # The site had this payment already, perhaps without its ID.
                there = (registration.payment_provider, registration.payment_session_id)
                if there == (provider, session_id) and payment_id:
                    registration.payment_id = payment_id
                    registration.paid_amount = details.get("amount", registration.paid_amount)
                    registration.save(update_fields=["payment_id", "paid_amount"])
                return
            # What staff mark as paid by hand is other money.
            reason = "paid"
        elif amount is not None and amount < registration.payment_amount:
            reason = "too_little"
        else:
            # It is the payment of this registration, so there is no question about it.
            LatePayment.objects.waiting().filter(
                provider=provider, session_id=session_id
            ).delete()
            _mark_as_paid(registration, provider, session_id, payment_id, amount)
            if not registration.holds_seats:
                reason = "no_place"
            elif not is_online(registration.event):
                reason = "offline"
            else:
                transaction.on_commit(lambda: tell_payment_arrived(registration))
                return

        # Who paid and then cancelled: staff have that question already, or answered it.
        if LatePayment.objects.filter(
            provider=provider, session_id=session_id, reason="cancelled"
        ).exists():
            return
        late, created = LatePayment.objects.get_or_create(
            provider=provider,
            session_id=session_id,
            defaults={
                "payment_id": payment_id,
                "amount": amount or (registration and registration.payment_amount),
                "registration": registration,
                "event_title": (registration.event.title if registration else event_title)[:255],
                "reason": reason,
                "site": site,
                "is_test": is_test,
            },
        )
    if created:
        logger.warning("Payment %s needs a decision of the staff: %s", late, reason)
        report_to_staff(late)


def close_open_checkout(registration):
    """The page of Stripe stays open for a day: nobody should pay there for nothing."""
    _close_page(registration, registration.stripe_page)


def _close_page(registration, session_id):
    if session_id:
        async_task(
            "apps.events.payment.close_stripe_checkout",
            session_id,
            site_pk=site_of(registration.event).pk,
        )


def _mark_as_paid(registration, provider, session_id, payment_id, amount, paid_on=None):
    if registration.stripe_page != session_id:
        close_open_checkout(registration)
    values = {
        "payment_status": "paid",
        "payment_provider": provider,
        "payment_session_id": session_id,
        "payment_id": payment_id,
        "paid_amount": amount,
        "paid_on": paid_on or timezone.localdate(),
    }
    for name, value in values.items():
        setattr(registration, name, value)
    registration.save(update_fields=list(values))


def decide(pk, decision):
    """
    Staff say what becomes of money that has arrived.

    "kept": the club keeps it, and if it was less than the price that is enough. Returns
    False if somebody else has already decided.
    """
    if decision not in ("refunded", "kept"):
        return False
    accepted = given_back = None
    with transaction.atomic():
        waiting = LatePayment.objects.waiting().filter(pk=pk).exclude(reason="unverified")
        payment = waiting.first()
        if payment is None:
            return False
        # The registration first, like record_payment.
        registration = (
            EventRegistration.objects.select_for_update()
            .filter(pk=payment.registration_id)
            .first()
        )
        if not waiting.update(decision=decision, decided_at=timezone.now()):
            return False
        if decision == "refunded":
            ledger.given_back(payment)
        if registration is None:
            return True
        if payment.reason == "too_little" and registration.payment_status in (
            "pending",
            "expired",
        ):
            # The book has it since it arrived.
            if decision == "kept":
                _mark_as_paid(
                    registration,
                    payment.provider,
                    payment.session_id,
                    payment.payment_id,
                    payment.amount,
                    paid_on=timezone.localdate(payment.received_at),
                )
                accepted = registration
            else:
                # With a new payment: this one is over.
                _forget_checkout(registration, payment.session_id)
                give_days_again(registration)
                given_back = registration
        elif decision == "refunded" and (
            payment.reason == "cancelled"
            # Not if the registration was paid with another payment.
            or (registration.payment_session_id, registration.payment_id)
            == (payment.session_id, payment.payment_id)
        ):
            is_left = ledger.name_what_is_left(registration)
            if not is_left and registration.payment_status != "refunded":
                registration.payment_status = "refunded"
                registration.refunded_on = timezone.localdate()
            registration.save(
                update_fields=[
                    "payment_status",
                    "payment_provider",
                    "payment_session_id",
                    "payment_id",
                    "paid_amount",
                    "paid_on",
                    "refunded_on",
                ]
            )
    if accepted:
        tell_payment_arrived(accepted)
    if given_back and given_back.awaits_payment:
        tell_to_pay(
            given_back,
            _(
                "The club has given back your payment of {amount} € for {event}, because it "
                "was less than the price. You can choose again how to pay."
            ),
            title=_("Payment given back: {event}"),
            amount=payment.amount,
        )
    return True


def _forget_checkout(registration, session_id):
    """Nobody takes or looks for money there any more, for example from an old page."""
    if registration.payment_session_id == session_id:
        registration.payment_session_id = ""
        registration.save(update_fields=["payment_session_id"])


NOT_A_TAX_DOCUMENT = _("This is not a tax document.")

# In the words that the person read when choosing.
WAYS_TO_PAY = {
    "stripe": _("Credit / Debit Card"),
    "paypal": _("PayPal"),
    "bank_transfer": _("Bank Transfer"),
    "": _("Outside the site"),
}


def _amount_paid(registration):
    """Without a second payment that staff have to decide about: the person reads about one."""
    own = max(registration.own_amount, registration.payment_amount)
    return min(registration.received_amount, own)


def payment_details(registration):
    """
    What the person reads about a payment that the club has, as names and values.

    In the active language, the same in the email and on the pages. Empty if nothing was
    paid. Where it is shown goes ``NOT_A_TAX_DOCUMENT`` too.
    """
    if not registration.has_money:
        return []
    # Who paid by card can have asked for a transfer before.
    by_transfer = registration.payment_provider == "bank_transfer"
    amount = number_format(_amount_paid(registration), decimal_pos=2)
    details = [
        (_("Test payment"), registration.is_test_payment and _("No money has moved.")),
        (_("Amount paid"), f"{amount} €"),
        (_("Paid on"), registration.paid_on and date_format(registration.paid_on)),
        (_("Way of paying"), WAYS_TO_PAY.get(registration.payment_provider)),
        (_("Payment reference"), by_transfer and registration.payment_reference),
        (_("Club"), club_name(site=site_of(registration.event), legal=True)),
    ]
    return [(str(name), str(value)) for name, value in details if value]


def tell_payment_arrived(registration):
    """
    Tell the person that the money is here and the place is sure.

    For a registration that has just become paid, after the commit. It says nothing if
    that is not true: nothing was paid, there is no place, the event is offline or over.
    The message is also the confirmation of the payment.
    """
    try:
        event = registration.event
        amount = _amount_paid(registration)
        if (
            registration.payment_provider == "free"
            or amount <= 0
            or not registration.holds_seats
            or not is_online(event)
            or event.original.start_date <= timezone.now()
            or services.notifications_are_paused()
        ):
            return
        if not registration.user:
            with override(registration.guest_language):
                send_registration_email(registration, paid_amount=amount)
            return

        def body():
            text = _(
                "We have received your payment of {amount} € for {event}. Your place on "
                "{date} is confirmed."
            ).format(
                amount=number_format(amount, decimal_pos=2),
                event=event.title,
                date=date_format(
                    timezone.localtime(event.original.start_date), "DATETIME_FORMAT"
                ),
            )
            details = [f"{name}: {value}" for name, value in payment_details(registration)]
            return "\n".join([text, "", *details, "", str(NOT_A_TAX_DOCUMENT)])

        services.create_notification(
            notification_type="payment_confirmed",
            title=lambda: _("Payment received: {event}").format(event=event.title),
            body=body,
            url=event.url or "",
            recipients=[registration.user],
            channels=["email"],
            content_object=registration,
        )
    except Exception:
        logger.exception("Failed to announce the payment of registration %s", registration.pk)


def refunds_to_decide(registration, reason="cancelled"):
    """
    A question for each payment that the club still has, whatever the state of the registration
    says. Not for those that are in the list already. The caller saves them.
    """
    waiting = {ledger.key_of(late) for late in registration.late_payments.waiting()}
    questions = [
        LatePayment(
            **values,
            registration=registration,
            event_title=registration.event.title[:255],
            reason=reason,
            site=site_of(registration.event),
        )
        for values in ledger.payments_there(registration)
    ]
    return [late for late in questions if ledger.key_of(late) not in waiting]


def write_down_refund(registration, *, deleted=False):
    """
    The person gave up a registration: staff decide about the money.

    Returns the payments to tell staff about after the commit.
    """
    # After the deletion nothing says any more whose a payment was: see signals.py.
    refunds = registration.refunds_before_deletion if deleted else refunds_to_decide(registration)
    for late in refunds:
        if deleted:
            late.registration = None
        late.save()
    return refunds


def ask_about_other_payments(registration):
    """
    Another payment settles the price, so those of the providers are too much.

    Returns the payments to tell staff about after the commit.
    """
    asked = []
    for late in refunds_to_decide(registration, reason="paid"):
        if late.session_id:
            # Staff can have kept it, for example because it was nearly the price.
            there = LatePayment.objects.filter(
                provider=late.provider, session_id=late.session_id
            ).exclude(reason="cancelled")
            if not there.update(reason="paid", decision="", decided_at=None):
                late.save()
            asked.append(there.get())
    return asked


def report_to_staff(late):
    """Tell staff about a payment that is already written down, or do nothing with None."""
    try:
        if late:
            tell_staff_about_payment(late)
    except Exception:
        # The payment is safe, and the hourly job tells staff.
        logger.exception("Failed to tell staff about payment %s", late)


def tell_staff_about_payment(late):
    from apps.events.staff import tell_staff

    if late.reason == "cancelled":
        text = _(
            "The person paid {amount} € and then cancelled the registration. The places are "
            "free again. Decide if the club gives the money back."
        )
    elif late.reason == "unverified":
        text = _(
            "PayPal does not say if the payment with ID {id} has arrived. The site asks again "
            "every hour. You can also look for it on the site of PayPal."
        )
    elif late.reason == "too_little":
        text = _(
            "{amount} € have arrived through {provider} with ID {id}, but the price is "
            "{price} €. The registration is not paid: accept the payment as it is, or "
            "give the money back."
        )
    else:
        text = _(
            "A payment has arrived through {provider} with ID {id}. {reason} No place "
            "was given for it: refund it, or decide what to do with it."
        )
    return tell_staff(
        late,
        title=lambda: _("Payment to check: {event}").format(event=late.event_title or "-"),
        body=lambda: text.format(
            provider=late.get_provider_display(),
            id=late.payment_id or late.session_id,
            reason=late.get_reason_display(),
            amount=number_format(late.amount or 0, decimal_pos=2),
            price=number_format(
                late.registration.payment_amount if late.registration else 0, decimal_pos=2
            ),
        ),
        url=reverse("events_late_payments"),
    )


def is_online(event):
    """Whether the event can be seen in at least one language."""
    versions = type(event).objects.filter(translation_key=event.translation_key)
    return versions.live().exists()


# ---------------------------------------------------------------------------
# Until when a place waits for its payment
# ---------------------------------------------------------------------------


def payment_settings_of(event):
    """
    The ways to pay of the site that the event belongs to, with its keys.

    Never those of the site of the request: people can open the page of a payment on
    another site, and the jobs have no request.
    """
    from apps.website.models.settings import PaymentSettings

    return PaymentSettings.for_site(site_of(event))


def transfer_deadline(event, payment_settings):
    """The days set by the club. Near the event, in time for a transfer, or its start."""
    start = event.original.start_date
    last = start if is_late_for_transfer(event) else last_moment_for_transfer(event)
    days = payment_settings.bank_transfer_expiry_days or 5
    return min(timezone.now() + timedelta(days=days), last)


def payment_deadline(event, payment_settings):
    """
    The same for who has not chosen a transfer, but at least a day, or until the event starts.

    The site closes what is not paid by then.
    """
    a_day = min(timezone.now() + timedelta(days=1), event.original.start_date)
    return max(transfer_deadline(event, payment_settings), a_day)


def can_pay_until(event, deadline):
    """Whether the site has a way to pay until then. It is too late for a transfer before."""
    providers = payment_settings_of(event).available_providers
    return in_time(providers, event, deadline) and is_online(event)


def in_time(providers, event, deadline):
    return any(
        provider != "bank_transfer" or deadline <= last_moment_for_transfer(event)
        for provider in providers
    )


def give_deadline(registration, payment_settings):
    """
    Who has a place and still has to pay gets a deadline. Returns if it is a new one.

    Without a way to pay on the site, people pay the club in person: no deadline.
    """
    if (
        registration.payment_expires_at
        or not registration.awaits_payment
        or not payment_settings.available_providers
    ):
        return False
    deadline = transfer_deadline if registration.chose_transfer else payment_deadline
    registration.payment_expires_at = deadline(registration.event, payment_settings)
    return True


def give_days_again(registration):
    """
    Who had to wait for an answer, or for the staff, has all the days to pay again.

    Not for a bank transfer: the site does not close it, and staff decide.
    """
    if registration.awaits_payment and not registration.chose_transfer:
        start_the_days(registration)


def ways_to_pay(registration, payment_settings):
    """What the person can choose now, and whether a transfer would arrive too late."""
    # Here people pay the whole price: who has paid a part writes to the club about the rest.
    if registration.is_too_late_to_pay or registration.real_amount > 0:
        return [], False
    providers = payment_settings.available_providers
    transfer_too_late = (
        "bank_transfer" in providers
        and not registration.payment_reference
        and is_late_for_transfer(registration.event)
    )
    if transfer_too_late:
        providers.remove("bank_transfer")
    event = registration.event
    if event.original.is_past or not is_online(event):
        # The club would have to give the money back. A transfer can be on its way.
        started = ["bank_transfer"] if registration.payment_reference else []
        providers = [provider for provider in providers if provider in started]
    return providers, transfer_too_late


def open_checkout(provider, registration, payment_settings, request):
    """The address where the person pays by card or with PayPal, "" if it does not work."""
    try:
        if provider == "stripe":
            address = create_stripe_checkout_session(registration, payment_settings, request)
        else:
            _order_id, address = create_paypal_order(registration, payment_settings, request)
    except Exception:
        logger.exception("%s opened no payment for registration %s", provider, registration.pk)
        _could_not_pay(registration, provider, payment_settings.site)
        return ""
    _could_pay(registration, provider, payment_settings)
    return address


def _could_not_pay(registration, provider, site, *, only_this_one=False):
    """The site does not close who could not pay: see apps/events/closing.py."""
    failures = CheckoutFailure.objects
    # It worked again in between: this is another time.
    registration.checkout_failures.filter(provider=provider, is_solved=True).update(
        failed_at=timezone.now()
    )
    write = failures.get_or_create if only_this_one else failures.update_or_create
    write(
        registration=registration,
        provider=provider,
        defaults={"site": site, "is_solved": only_this_one},
    )


def _could_pay(registration, provider, payment_settings):
    # Another provider can still not work, for the others too.
    registration.checkout_failures.update(registration=None)
    here = CheckoutFailure.objects.filter(site=payment_settings.site, provider=provider)
    an_hour_ago = timezone.now() - timedelta(hours=1)
    # Who had to try twice is no reason to write to everybody.
    was_broken = here.filter(is_solved=False, failed_at__lt=an_hour_ago).exists()
    before = working_providers(payment_settings)
    here.update(is_solved=True)
    CheckoutFailure.objects.filter(registration=None, is_solved=True).delete()
    if was_broken:
        can_pay_again(payment_settings, before)


def _remember_checkout(registration, provider, session_id):
    """
    The registration has room for one, so the page of Stripe opened before is closed.

    Returns False if nobody has to pay any more: the registration can change while the
    provider opens the new page.
    """
    with transaction.atomic():
        stored = EventRegistration.objects.select_for_update().filter(pk=registration.pk).first()
        to_pay = stored and stored.awaits_payment and not stored.payment_question
        if to_pay:
            _close_page(stored, stored.stripe_page)
            for name, value in (("payment_session_id", session_id), ("payment_provider", provider)):
                setattr(stored, name, value)
                setattr(registration, name, value)
            stored.save(update_fields=["payment_session_id", "payment_provider"])
        elif provider == "stripe":
            _close_page(registration, session_id)
    if to_pay:
        return True
    if stored:
        registration.refresh_from_db()
    return False


def _way_back(registration, request):
    """Where the provider sends the person after the payment, and who gives up."""
    from apps.events.guests import guest_url

    if registration.user_id:
        # The site of the request: the member is signed in there.
        site = Site.find_for_request(request)
        pages = [
            events_area_url(page, args=[registration.pk], site=site)
            for page in ("payment_success", "payment_cancel")
        ]
    else:
        pages = [guest_url(registration), guest_url(registration) + "?unpaid=1"]
    return [request.build_absolute_uri(page) for page in pages]


def deadline_note(registration):
    """A sentence for the messages, "" without a deadline. In the active language."""
    if not (registration.awaits_payment and registration.payment_expires_at):
        return ""
    closes = not why_staff_decide(registration, once_told=True)
    return pay_by(registration.payment_expires_at, closes=closes)


def pay_by(deadline, *, closes):
    """The same sentence before the registration. It closes at that minute, so it says the hour."""
    deadline = timezone.localtime(deadline)
    if closes:
        return _(
            "Pay by {date}: a registration that is not paid by then cancels itself."
        ).format(date=date_format(deadline, "DATETIME_FORMAT"))
    return _("Pay by {date}: after that day the club can cancel the registration.").format(
        date=date_format(deadline)
    )


def deadline_before_registering(event, payment_settings, user):
    """What who is about to register reads about the time to pay, "" without a way to pay."""
    providers = payment_settings.available_providers
    if not providers:
        return ""
    # Then the transfer of a guest starts with the registration: see guests.offer_transfer().
    if not user and providers == ["bank_transfer"] and not is_late_for_transfer(event):
        return pay_by(transfer_deadline(event, payment_settings), closes=False)
    deadline = payment_deadline(event, payment_settings)
    return pay_by(deadline, closes=closes_if_unpaid(event, deadline, user))


def closed_note(registration):
    """Why the site has closed the registration and what to do, "" if it has not."""
    if registration.status != "cancelled" or not registration.closed_by_site_at:
        return ""
    why = _("Your registration for {event} was not paid by {date}, so the site has cancelled it.").format(
        event=registration.event.title,
        date=date_format(timezone.localtime(registration.payment_expires_at), "DATETIME_FORMAT"),
    )
    if registration.payment_status != "expired":  # The money arrived later.
        return why
    return "{} {}".format(
        why,
        _(
            "You have paid nothing and your place is free again. If you still want to come, "
            "register again on the page of the event, as long as the registrations are open."
        ),
    )


# ---------------------------------------------------------------------------
# Bank transfer
# ---------------------------------------------------------------------------


def generate_payment_reference(registration):
    """
    The reference that the person writes in the bank transfer, for example EVT-42-1375-S.

    The numbers of the event and of the registration: nobody else can have the same. The
    letter at the end tells if a digit is wrong or two are swapped. References of before look
    like EVT-00042-A7B3: they stay valid and nobody gets a new one.
    """
    numbers = int(f"{registration.event_id}{registration.pk}")
    letter = "TRWAGMYFPDXBNJZSQVHLCKE"[numbers % 23]
    return f"EVT-{registration.event_id}-{registration.pk}-{letter}"


def last_moment_for_transfer(event):
    """A transfer takes days: the one for this event must arrive the day before."""
    return event.original.start_date - timedelta(days=1)


def is_late_for_transfer(event):
    """Nobody can start a transfer now. Those started before keep their deadline."""
    return last_moment_for_transfer(event) < timezone.now()


def resume_bank_transfer(registration):
    """
    Go back to a transfer that nobody could start now. Returns False if there is none.

    Its deadline does not move: staff decide.
    """
    if not registration.payment_reference or not is_late_for_transfer(registration.event):
        return False
    registration.payment_provider = "bank_transfer"
    registration.save(update_fields=["payment_provider"])
    return True


def start_bank_transfer(registration, payment_settings):
    """
    The registration waits for a transfer: write down its reference and its deadline.

    Both stay the same if the person had already chosen a transfer. Also a deadline that has
    passed stays: staff know about it and decide.
    Returns False, and writes nothing, if it is too late for a transfer or nobody has to pay
    any more.
    """
    if is_late_for_transfer(registration.event):
        return False

    with transaction.atomic():
        # Locked: the site can be closing it at this moment.
        stored = EventRegistration.objects.select_for_update().get(pk=registration.pk)
        if not stored.awaits_payment:
            registration.refresh_from_db()
            return False
        registration.payment_provider = "bank_transfer"
        first_time = not registration.payment_reference
        if first_time:
            registration.payment_reference = generate_payment_reference(registration)
        if not registration.is_overdue and (first_time or not registration.payment_expires_at):
            registration.payment_expires_at = transfer_deadline(
                registration.event, payment_settings
            )
        registration.save(
            update_fields=["payment_provider", "payment_reference", "payment_expires_at"]
        )
    return True


# ---------------------------------------------------------------------------
# Stripe Checkout
# ---------------------------------------------------------------------------


def configure_stripe(secret_key):
    """
    Set the Stripe key and the pinned API version (settings.STRIPE_API_VERSION).

    Just before each question: the key is one for the whole process, and the site before can
    have had another one. The web server and the worker do one thing at a time.
    """
    if stripe is None:
        raise RuntimeError("stripe package is not installed")
    stripe.api_key = secret_key
    stripe.api_version = settings.STRIPE_API_VERSION
    if stripe.default_http_client is None:
        # Its own limits are 80 seconds and two more tries: the worker stops a task before.
        stripe.default_http_client = stripe.RequestsClient(timeout=(5, 15))
        stripe.max_network_retries = 1


def create_stripe_checkout_session(registration, payment_settings, request):
    """
    Create a Stripe Checkout Session and return the session URL.

    Args:
        registration: EventRegistration instance (must have payment_amount > 0).
        payment_settings: PaymentSettings instance (must have stripe_enabled=True).
        request: Django HttpRequest (for building absolute URLs).

    Returns:
        str: The Stripe Checkout Session URL for redirect.

    Raises:
        stripe.StripeError: On Stripe API failure.
        RuntimeError: If stripe library is not installed.
    """
    if stripe is None:
        raise RuntimeError("stripe package is not installed")

    configure_stripe(payment_settings.stripe_secret_key)

    success_url, cancel_url = _way_back(registration, request)
    success_url += "?session_id={CHECKOUT_SESSION_ID}"

    session = stripe.checkout.Session.create(
        allowed_payment_method_types=["card"],
        line_items=[
            {
                "price_data": {
                    "currency": "eur",
                    "product_data": {
                        "name": registration.event.title,
                    },
                    "unit_amount": int(registration.payment_amount * 100),
                },
                "quantity": 1,
            }
        ],
        mode="payment",
        success_url=success_url,
        cancel_url=cancel_url,
        client_reference_id=str(registration.pk),
        metadata={
            "registration_id": str(registration.pk),
            "event_id": str(registration.event_id),
            # Two sites can share an account, and then both hear about the payment.
            "site_id": str(payment_settings.site_id),
            # For staff, if the page is deleted before the payment. Stripe takes 500
            # characters.
            "event": registration.event.title[:255],
        },
    )

    return session.url if _remember_checkout(registration, "stripe", session.id) else ""


# So long Stripe says again a payment that another site has to hear about.
REPEAT_FOR = timedelta(days=1)


def record_stripe_payment(session, sites, paid_at=None):
    """
    Write down a paid Checkout Session, as the webhook or Stripe itself describes it.

    A person can open more than one session for a registration, for example in two
    tabs, and the registration remembers only the last one.

    ``sites`` are those whose account says so: the ones whose secret signed the message, or
    the one whose key asked. An account pays only the registrations of its own sites, or who
    manages a site could mark as paid those of another one.

    Returns False if the payment is of another site and nobody has written it down: then
    Stripe has to say it again. A day after ``paid_at`` staff get it to decide about.
    """
    # StripeObject has no .get() since stripe 15
    metadata = getattr(session, "metadata", None)
    registration_id = str(getattr(metadata, "registration_id", ""))
    event_id = str(getattr(metadata, "event_id", ""))
    # Another shop can share the account of Stripe.
    is_ours = registration_id.isdigit() and event_id.isdigit()

    payment_id = getattr(session, "payment_intent", None) or ""

    sites = {str(site.pk): site for site in sites}
    opened_by = str(getattr(metadata, "site_id", ""))
    if opened_by and opened_by not in sites:
        # Sites with the same account: each has its own webhook, and hears this from there. If
        # it does not, for example with an old secret, the payment must not get lost.
        is_here = opened_by.isdigit() and Site.objects.filter(pk=opened_by).exists()
        if not (is_here and is_ours) or ledger.is_written("stripe", session.id, payment_id):
            return True
        logger.info("Stripe: session %s is of site %s, not written down", session.id, opened_by)
        if paid_at is None or timezone.now() - paid_at < REPEAT_FOR:
            return False
        # From here on this account cannot pay a registration of the other site.

    same_session = Q(payment_session_id=session.id)
    registration = None
    if is_ours:
        registration = EventRegistration.objects.filter(
            same_session | Q(event_id=event_id), pk=registration_id
        ).first()
    if registration is None:
        registration = EventRegistration.objects.filter(same_session).order_by("pk").first()
    if registration and str(site_of(registration.event).pk) not in sites:
        logger.warning(
            "Stripe: session %s is for registration %s of another site", session.id, registration.pk
        )
        registration = None  # The money is there, so staff decide.
    if registration is None and not is_ours:
        logger.warning("Stripe: no registration found for session %s", session.id)
        return True

    cents = getattr(session, "amount_total", None)
    record_payment(
        "stripe",
        session.id,
        payment_id,
        registration_pk=registration and registration.pk,
        amount=Decimal(cents) / 100 if cents else None,
        event_title=str(getattr(metadata, "event", "")),
        site=sites.get(opened_by) or next(iter(sites.values()), None),
        is_test=getattr(session, "livemode", None) is False,
    )
    return True


def check_stripe_session(registration):
    """
    Ask Stripe if the money is there. Returns "paid", "unpaid" or "unknown".

    Who comes back from Stripe can be faster than the webhook, and the hourly job asks about
    who does not come back.
    """
    if registration.payment_status == "paid":
        return "paid"
    session_id = registration.stripe_page
    if not session_id:
        return "unpaid"
    payment_settings = payment_settings_of(registration.event)
    if not payment_settings.stripe_secret_key:
        return "unknown"
    try:
        configure_stripe(payment_settings.stripe_secret_key)
        session = stripe.checkout.Session.retrieve(session_id)
        if session.payment_status == "paid":
            record_stripe_payment(session, [payment_settings.site])
            registration.refresh_from_db()
            return "paid"
        status = getattr(session, "status", None)
    except Exception as error:
        if getattr(error, "code", None) != "resource_missing":
            logger.exception(
                "Stripe payment verification failed for registration %s", registration.pk
            )
            return "unknown"
        # Another account, or the club has left the test mode. Perhaps the person has paid there.
        status = "expired"
        _could_not_pay(registration, "stripe", payment_settings.site, only_this_one=True)

    if status == "expired":
        _forget_stripe_page(registration, session_id)
    return "unpaid" if status in ("open", "expired") else "unknown"


def _forget_stripe_page(registration, session_id):
    """Nobody can pay there any more. The person can have opened another one now."""
    EventRegistration.objects.with_stripe_page().filter(
        pk=registration.pk, payment_session_id=session_id
    ).update(payment_session_id="")
    registration.payment_session_id = ""


def end_open_payment(registration):
    """
    Before the site closes a registration that nobody paid in time: is there any money?

    Returns "unpaid" if nothing can arrive any more from the payment that the person had
    opened, "paid", or "unknown" if the provider does not say so. Then the place stays.
    """
    if registration.stripe_page:
        return _end_stripe_page(registration)
    order_id = registration.payment_session_id
    outcome = _look_at_paypal(registration) if order_id else "unpaid"
    if order_id and outcome == "unpaid" and not ledger.is_written("paypal", order_id):
        # Only the site could take that money, and it is too late. An order in the book is paid:
        # then it is the other account of PayPal, for the tests or the real one, that knows it.
        _forget_checkout(registration, order_id)
    return outcome


def _end_stripe_page(registration):
    outcome = check_stripe_session(registration)
    session_id = registration.stripe_page
    if outcome != "unpaid" or not session_id:
        return outcome
    try:
        stripe.checkout.Session.expire(session_id)
    except Exception as error:
        # So Stripe answers also while somebody is paying there.
        logger.info("Session %s was not closed: %s", session_id, type(error).__name__)
        return "unknown"
    _forget_stripe_page(registration, session_id)
    return "unpaid"


def close_stripe_checkout(session_id, last_try=False, site_pk=None):
    """
    Job: nobody can pay in this session any more. It may have ended by itself.

    Stripe keeps the page open while a payment is in progress, so there is a second try.
    ``site_pk`` is the site that opened the session. The jobs from before there was more
    than one do not have it: they are for the main site.
    """
    from apps.website.models.settings import PaymentSettings

    which = {"pk": site_pk} if site_pk else {"is_default_site": True}
    site = Site.objects.filter(**which).first()
    if site is None:
        return
    payment_settings = PaymentSettings.for_site(site)
    if not payment_settings.stripe_secret_key:
        return
    try:
        configure_stripe(payment_settings.stripe_secret_key)
        stripe.checkout.Session.expire(session_id)
    except Exception as error:
        logger.info("Session %s was not closed: %s", session_id, type(error).__name__)
        # Perhaps somebody has just paid there.
        try:
            session = stripe.checkout.Session.retrieve(session_id)
            if session.payment_status == "paid":
                record_stripe_payment(session, [site])
            still_open = session.status == "open"
        except Exception as error:
            logger.exception("Stripe does not say if session %s is paid", session_id)
            still_open = getattr(error, "code", None) != "resource_missing"
        if still_open and not last_try:
            schedule(
                "apps.events.payment.close_stripe_checkout",
                session_id,
                True,
                site_pk=site.pk,
                next_run=timezone.now() + timedelta(minutes=5),
            )


# ---------------------------------------------------------------------------
# PayPal Orders API (via httpx)
# ---------------------------------------------------------------------------

# A capture needs up to three requests, and the worker stops a task after a minute.
PAYPAL_TIMEOUT = httpx.Timeout(12, connect=5)


def get_paypal_access_token(payment_settings):
    """
    Obtain a PayPal OAuth2 access token using client credentials.

    Args:
        payment_settings: PaymentSettings instance.

    Returns:
        str: Bearer access token.

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
    """
    with httpx.Client(timeout=PAYPAL_TIMEOUT) as client:
        response = client.post(
            f"{payment_settings.paypal_base_url}/v1/oauth2/token",
            auth=(payment_settings.paypal_client_id, payment_settings.paypal_secret),
            data={"grant_type": "client_credentials"},
            headers={"Accept": "application/json"},
        )
        response.raise_for_status()
        return response.json()["access_token"]


def create_paypal_order(registration, payment_settings, request):
    """
    Create a PayPal order and return (order_id, approval_url).

    Args:
        registration: EventRegistration instance.
        payment_settings: PaymentSettings instance.
        request: Django HttpRequest.

    Returns:
        tuple[str, str]: (order_id, approval_url).

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
        ValueError: If no approval link found in response.
    """
    access_token = get_paypal_access_token(payment_settings)

    from apps.events.guests import guest_url

    if registration.user_id:
        return_url = reverse("events:paypal_return", args=[registration.pk])
    else:
        return_url = guest_url(registration, page="guest_paypal_return")
    return_url = request.build_absolute_uri(return_url)
    cancel_url = _way_back(registration, request)[1]

    order_body = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": str(registration.pk),
                "description": registration.event.title[:127],
                "amount": {
                    "currency_code": "EUR",
                    "value": f"{registration.payment_amount:.2f}",
                },
            }
        ],
        "payment_source": {
            "paypal": {
                "experience_context": {
                    "return_url": return_url,
                    "cancel_url": cancel_url,
                    "user_action": "PAY_NOW",
                }
            }
        },
    }

    with httpx.Client(timeout=PAYPAL_TIMEOUT) as client:
        response = client.post(
            f"{payment_settings.paypal_base_url}/v2/checkout/orders",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=order_body,
        )
        response.raise_for_status()
        data = response.json()

    order_id = data["id"]

    # Find the approval URL from response links
    approval_url = None
    for link in data.get("links", []):
        if link.get("rel") == "payer-action":
            approval_url = link["href"]
            break

    if not approval_url:
        raise ValueError(
            f"No payer-action link found in PayPal order response: {data}"
        )

    return order_id, approval_url if _remember_checkout(registration, "paypal", order_id) else ""


def capture_paypal_order(order_id, payment_settings, *, only_look=False):
    """
    Capture a previously approved PayPal order.

    The status of the order is not enough: it is COMPLETED also if the capture is still
    pending, was refused or was given back. If the answer does not say what happened to the
    capture, the order does: the money may have moved.

    Args:
        order_id: PayPal order ID string.
        payment_settings: PaymentSettings instance.
        only_look: Ask for the order and move no money.

    Returns:
        dict: 'status' of the capture in the words of PayPal, "REFUSED" if PayPal refused
        it, "" if nobody knows; 'id' and 'amount' of the capture.

    Raises:
        httpx.HTTPStatusError: On PayPal API failure.
    """
    access_token = get_paypal_access_token(payment_settings)
    order_url = f"{payment_settings.paypal_base_url}/v2/checkout/orders/{order_id}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    captures = []
    refused = False

    with httpx.Client(timeout=PAYPAL_TIMEOUT) as client:
        if not only_look:
            try:
                response = client.post(
                    f"{order_url}/capture",
                    headers={
                        **headers,
                        # Always the same for an order: PayPal takes the money once.
                        "PayPal-Request-Id": f"capture-{order_id}",
                        "Prefer": "return=representation",
                    },
                    content=b"",
                )
                # PayPal refuses also what it has already taken.
                refused = (
                    response.status_code == 422
                    and "ORDER_ALREADY_CAPTURED" not in response.text
                )
                response.raise_for_status()
                captures = _captures_of(response.json())
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                logger.warning(
                    "PayPal did not confirm the capture of order %s: %s",
                    order_id,
                    type(error).__name__,
                )
        if not captures:
            response = client.get(order_url, headers=headers)
            response.raise_for_status()
            order = response.json()
            captures = _captures_of(order)
            refused = refused and order.get("status") != "COMPLETED"

    if not captures:
        # Not the whole answer: it has the name and the address of the payer.
        logger.warning("PayPal has no capture for order %s", order_id)
        return {"status": "REFUSED" if refused else "", "id": "", "amount": None}

    # Of more attempts, the one that took the money or still can.
    capture = next(
        (c for status in ("COMPLETED", "PENDING") for c in captures if c["status"] == status),
        captures[-1],
    )
    return {
        "status": capture["status"],
        "id": capture["id"],
        "amount": Decimal(capture["amount"]["value"]),
    }


def _captures_of(order):
    units = order.get("purchase_units") or [{}]
    return units[0].get("payments", {}).get("captures", [])


def _write_down_capture(capture, order_id, *, registration_pk, event_title, account):
    """
    Returns "paid", "unpaid", or "unknown" if it is not clear what happened. ``account`` are the
    settings whose keys asked PayPal.
    """
    if capture["status"] == "COMPLETED":
        record_payment(
            "paypal",
            order_id,
            capture["id"],
            registration_pk=registration_pk,
            amount=capture["amount"],
            event_title=event_title,
            site=account.site,
            is_test=account.is_test_mode,
        )
        return "paid"
    if capture["status"] in ("REFUSED", "DECLINED", "FAILED", "REFUNDED"):
        return "unpaid"
    return "unknown"


def _close_doubt(order_id):
    """
    PayPal took no money. Returns whether nobody had answered the question before.

    Then the person, who could not pay in the meantime, has all the days again.
    """
    doubts = LatePayment.objects.filter(
        provider="paypal", session_id=order_id, reason="unverified"
    )
    found = doubts.first()
    if found is None:
        return False
    with transaction.atomic():
        # The registration first, like record_payment.
        registration = (
            EventRegistration.objects.select_for_update().filter(pk=found.registration_id).first()
        )
        doubt = doubts.select_for_update().first()
        if doubt is None:
            return False
        doubt.delete()
        if registration and not doubt.decision:
            give_days_again(registration)
    return not doubt.decision


def _note_pending(capture, order_id):
    """Staff read that PayPal knows the payment: see ``LatePayment.is_pending``."""
    if capture.get("status") == "PENDING":
        LatePayment.objects.filter(
            provider="paypal", session_id=order_id, reason="unverified"
        ).update(payment_id=capture["id"], amount=capture["amount"])


def settle_paypal_order(registration, payment_settings):
    """
    Take the money of the order that the person has just approved.

    Returns "paid", "unpaid", or "unknown" if PayPal does not say what happened. The money
    may have moved, so staff find the order with the payments to check, and the hourly job
    asks again.
    """
    if registration.payment_status == "paid":
        return "paid"
    if (
        registration.payment_provider != "paypal"
        or not registration.payment_session_id
        or not registration.holds_seats
        or registration.is_too_late_to_finish
        or not is_online(registration.event)
    ):
        # The money moves only with the capture: nothing to give back.
        return "unpaid"

    order_id = registration.payment_session_id
    capture = {}
    try:
        capture = capture_paypal_order(order_id, payment_settings)
        outcome = _write_down_capture(
            capture,
            order_id,
            registration_pk=registration.pk,
            event_title=registration.event.title,
            account=payment_settings,
        )
    except Exception:
        logger.exception("PayPal capture failed for registration %s", registration.pk)
        outcome = "unknown"

    if outcome == "unpaid":
        _close_doubt(order_id)
    elif outcome == "unknown":
        _open_doubt(registration, order_id, capture, payment_settings)
    return outcome


def _open_doubt(registration, order_id, capture, payment_settings):
    LatePayment.objects.get_or_create(
        provider="paypal",
        session_id=order_id,
        defaults={
            "amount": registration.payment_amount,
            # It can have been deleted while PayPal was busy.
            "registration": EventRegistration.objects.filter(pk=registration.pk).first(),
            "event_title": registration.event.title[:255],
            "reason": "unverified",
            "site": payment_settings.site,
            "is_test": payment_settings.is_test_mode,
        },
    )
    _note_pending(capture, order_id)


def _look_at_paypal(registration):
    """
    The order of who never came back. It takes no money: see ``end_open_payment``.

    The site takes the money when the person comes back. If it stopped just then, PayPal has
    a payment that nobody has written down.
    """
    order_id = registration.payment_session_id
    try:
        payment_settings = payment_settings_of(registration.event)
        capture = capture_paypal_order(order_id, payment_settings, only_look=True)
    except Exception as error:
        response = getattr(error, "response", None)
        if response is not None and response.status_code == 404 and "/orders/" in str(response.url):
            return "unpaid"  # PayPal forgets the orders that nobody paid.
        logger.warning(
            "PayPal does not say if order %s is paid: %s", order_id, type(error).__name__
        )
        return "unknown"
    if not capture["status"]:
        return "unpaid"
    outcome = _write_down_capture(
        capture,
        order_id,
        registration_pk=registration.pk,
        event_title=registration.event.title,
        account=payment_settings,
    )
    if outcome == "unknown":
        _open_doubt(registration, order_id, capture, payment_settings)
    return outcome


def find_paid_order(registration):
    """
    Staff set a payment of PayPal to pending. If PayPal still has it as completed, the
    registration is paid again. It takes no money, and the book has it already: nothing to ask
    the staff if the answer is another one.
    """
    order_id = registration.payment_session_id
    account = payment_settings_of(registration.event)
    if not registration.movements.filter(
        session_id=order_id, is_test=account.is_test_mode
    ).exists():
        return  # The other account of PayPal, for the tests or the real one, does not know it.
    capture = capture_paypal_order(order_id, account, only_look=True)
    if capture["status"] == "COMPLETED":
        _write_down_capture(
            capture,
            order_id,
            registration_pk=registration.pk,
            event_title=registration.event.title,
            account=account,
        )


def _waiting_for(late):
    """The registration of a payment in doubt, if it still waits for this order, or None."""
    registration = EventRegistration.objects.filter(
        pk=late.registration_id, payment_provider="paypal", payment_session_id=late.session_id
    ).first()
    if registration and registration.awaits_payment and is_online(registration.event):
        return registration
    return None


def _account_of(late):
    """The settings with the keys that the order was made with."""
    account = _settings_of(late)
    if late.is_test:
        # Only here, never saved: the club can take real money by now.
        account.payment_mode = "test"
    return account


def _settings_of(late):
    from apps.website.models.settings import PaymentSettings

    if late.site:
        return PaymentSettings.for_site(late.site)
    # From before the site was written down.
    if late.registration:
        return payment_settings_of(late.registration.event)
    return PaymentSettings.for_site(Site.objects.get(is_default_site=True))


def ask_paypal_again(late):
    """
    Look again for a payment in doubt. Returns "paid", "unpaid", "unknown", or "closed" if
    PayPal took no money and somebody had already answered.

    The site takes the money only if the registration still waits for this order: the
    person has approved it. Otherwise it only looks if the money has already moved. So it
    does after staff said that nothing has arrived: the person can have paid again.
    """
    still_waits = not late.decision and _waiting_for(late)
    try:
        payment_settings = _account_of(late)
        capture = capture_paypal_order(
            late.session_id, payment_settings, only_look=not still_waits
        )
        outcome = _write_down_capture(
            capture,
            late.session_id,
            registration_pk=late.registration_id,
            event_title=late.event_title,
            account=payment_settings,
        )
    except Exception as error:
        logger.warning(
            "PayPal does not say what happened to order %s: %s",
            late.session_id,
            type(error).__name__,
        )
        return "unknown"

    if outcome == "unknown":
        _note_pending(capture, late.session_id)
    elif outcome == "unpaid":
        if not _close_doubt(late.session_id):
            return "closed"
        # As it is now. Who got the money back knows it from PayPal.
        registration = _waiting_for(late)
        if registration and capture["status"] != "REFUNDED":
            tell_to_pay(registration)
    return outcome


def answer_doubt(pk, *, arrived):
    """
    Staff looked for a payment in doubt on the site of PayPal and say what they found.

    Returns False if the question is no longer open.
    """
    with transaction.atomic():
        question = LatePayment.objects.waiting().filter(pk=pk, reason="unverified")
        late = question.first()
        if late is None:
            return False
        # The registration first, like record_payment. Then the question once more: somebody
        # else can have answered it while this one waited.
        registration = (
            EventRegistration.objects.select_for_update()
            .filter(pk=late.registration_id)
            .first()
        )
        late = question.select_for_update().first()
        if late is None:
            return False
        if arrived:
            record_payment(
                "paypal",
                late.session_id,
                late.payment_id,
                registration_pk=late.registration_id,
                amount=late.amount,
                event_title=late.event_title,
                site=late.site,
                is_test=late.is_test,
            )
            return True
        question.update(decision="not_arrived", decided_at=timezone.now())
        chooses_again = (
            registration is not None
            and registration.payment_session_id == late.session_id
            and registration.awaits_payment
        )
        if chooses_again:
            _forget_checkout(registration, late.session_id)
            give_days_again(registration)
    if chooses_again:
        # The money of a pending payment can still arrive.
        tell_to_pay(registration, TRY_AGAIN if late.is_pending else None)
    return True


TRY_AGAIN = _("Your payment was not completed. You can choose again how to pay.")


def tell_to_pay(
    registration,
    text=None,
    title=_("Payment not received: {event}"),
    amount=0,
    at_once=False,
):
    """
    Tell the person that there is still something to pay, and until when.

    Without ``text`` after a payment in doubt: the person read that it was being processed.
    ``at_once`` is for a job that has to know if the message has left: then it returns that.
    """
    try:
        event = registration.event

        def news():
            return (
                text
                or _(
                    "PayPal did not take your payment for {event}, so you have paid nothing. "
                    "You can choose again how to pay."
                )
            ).format(
                event=event.title,
                amount=number_format(amount, decimal_pos=2),
                price=number_format(registration.payment_amount, decimal_pos=2),
            )

        if not registration.user:
            with override(registration.guest_language):
                # The email has the deadline by itself.
                return send_registration_email(
                    registration, news=(title.format(event=event.title), news())
                )
        with override(services.get_email_language(registration.user)):
            url = events_area_url(
                "payment_choice",
                args=[registration.pk],
                default=event.url,
                site=site_of(event),
            )
        notices = services.create_notification(
            notification_type="payment_instructions",
            title=lambda: title.format(event=event.title),
            body=lambda: f"{news()} {deadline_note(registration)}".strip(),
            url=url,
            recipients=[registration.user],
            channels=["email"],
            content_object=registration,
        )
        if at_once:
            registration.told_with = notices[0] if notices else None
            return bool(notices) and send_now(notices[0])
        remember_told(registration, notices)
    except Exception:
        logger.exception("Failed to tell who made registration %s", registration.pk)
    return False
